"""Screenshot/input flow. Retains confirmed images in memory, never writes them."""
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QGuiApplication, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QLabel, QListWidget, QVBoxLayout

from app.capture import windows
from app.capture.region import Region, all_screens
from app.paths import plain_python
from app.workers.tasks import State, Tasks

MAX_IMAGES = 8
MAX_BYTES = 192 * 2**20


def verified(image):
    if image.isNull():
        raise ValueError("未读取到有效图片。")
    if image.width() * image.height() > windows.MAX_PIXELS or image.sizeInBytes() > MAX_BYTES:
        raise ValueError("图片超过 3200 万像素或内存限制。")
    image.setDevicePixelRatio(1)
    return image


def read_image(path):
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > windows.MAX_PIXELS:
        raise ValueError(f"{Path(path).name}：图片格式无效或超过 3200 万像素。")
    image = reader.read()
    if image.isNull():
        raise ValueError(f"{Path(path).name}：{reader.errorString()}")
    return verified(image)


class Inputs(QObject):
    changed = Signal(int)
    notice = Signal(str)
    accepted = Signal(list, bool, bool)
    cleared = Signal()
    capture_active = Signal(bool)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.images = []
        self.region = None
        self.grab_token = None
        self.restore = False
        self.translate_capture = False
        self.worker = Tasks(self)
        self.worker.succeeded.connect(self._native_result)
        self.worker.failed.connect(lambda _job, error: self.notice.emit(error))

    def busy(self):
        return self.region is not None or self.grab_token is not None or self.worker.state == State.RUNNING

    def screen(self, region=True, *, translate=False):
        if self.busy():
            return
        self.restore = self.window.isVisible() and not self.window.isMinimized()
        self.translate_capture = translate
        if self.window.isVisible():
            self.window.hide()
        marker = self.grab_token = object()
        self.capture_active.emit(True)
        # Allow the compositor to remove this window before taking the desktop snapshot.
        QTimer.singleShot(30, lambda: self._grab(marker, region))

    def _grab(self, marker, region):
        if marker is not self.grab_token:
            return
        self.grab_token = None
        try:
            frames = all_screens(current=not region)
            if region:
                session = self.region = Region(frames, self, confirm_manually=self.window.settings.value.confirm_region)
                session.completed.connect(lambda image: self._region_done("区域截图", image))
                session.cancelled.connect(lambda: self._region_done(None))
                session.failed.connect(lambda error: self._region_done(None, error=error))
                session.open()
            else:
                self._accept_screen("全屏截图", frames[0].image)
        except (ValueError, OSError, RuntimeError) as exc:
            if self.region is not None:
                self._region_done(None, error=str(exc))
            else:
                self._recover(str(exc))

    def _region_done(self, label, image=None, error=None):
        session, self.region = self.region, None
        if session is not None:
            if not session.closed:
                session._close()
            session.deleteLater()
        if label is not None:
            self._accept_screen(label, image)
        else:
            self._recover(error or "已取消截图；原输入和剪贴板未修改。")

    def _recover(self, message):
        if self.restore:
            self.window.reveal()
        self.notice.emit(message)
        self.restore = False
        self.translate_capture = False
        self.capture_active.emit(False)

    def _accept_screen(self, label, image):
        prefer = self.window.settings.value
        silent = prefer.silent_capture and self.window.tray is not None and (prefer.auto_ocr or self.translate_capture)
        try:
            self.accept([(label, image)], translate=self.translate_capture, silent=silent)
        finally:
            self.capture_active.emit(False)

    def cancel(self):
        if self.region is not None:
            self.region.cancel()
        elif self.grab_token is not None:
            self.grab_token = None
            self._recover("已取消截图。")
        elif self.worker.state == State.RUNNING:
            self.worker.cancel()
            self.notice.emit("已取消窗口截图。")

    def close(self):
        self.restore = False
        self.cancel()
        self.worker.shutdown()

    def choose_window(self):
        if self.busy():
            return
        entries = windows.windows()
        if not entries:
            self.notice.emit("未找到可选窗口。")
            return
        labels = [f"{i}. {title}" + ("（已最小化）" if minimized else "")
                  for i, (_, _, title, minimized) in enumerate(entries, 1)]
        choice, ok = QInputDialog.getItem(self.window, "窗口截图", "选择要捕获的窗口", labels, 0, False)
        if ok:
            hwnd, pid, _, minimized = entries[labels.index(choice)]
            if minimized:
                self.notice.emit("请先恢复目标窗口，再重新截图。")
            else:
                self.capture_window(hwnd, pid)

    def capture_window(self, hwnd, pid):
        script = Path(windows.__file__).resolve()
        try:
            self.worker.start(plain_python(), [script, str(hwnd), str(pid)], timeout_ms=4500)
        except (OSError, RuntimeError) as exc:
            self.notice.emit(str(exc))
            return
        self.notice.emit("正在请求目标窗口绘制截图…")

    def _native_result(self, _task, data):
        # Let Qt detect the BMP header; its optional format argument is binding-sensitive.
        self.accept([("窗口截图", QImage.fromData(data))])

    def clipboard(self):
        if not self.busy():
            image = QGuiApplication.clipboard().image()
            if image.isNull():
                self.notice.emit("剪贴板没有图片。")
            else:
                self.accept([("剪贴板图片", image)])

    def choose_files(self):
        if self.busy():
            return
        paths, _ = QFileDialog.getOpenFileNames(self.window, "导入图片", "",
                                                "图片 (*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff);;所有文件 (*)")
        if paths:
            self.files(paths)

    def files(self, paths):
        if self.busy():
            return
        try:
            if not paths or len(paths) > MAX_IMAGES:
                raise ValueError(f"一次最多导入 {MAX_IMAGES} 张图片。")
            # Bound decoded memory incrementally, even if all files are large.
            images, total = [], 0
            for path in paths:
                image = read_image(path)
                total += image.sizeInBytes()
                if total > MAX_BYTES:
                    raise ValueError("批量图片超过 192 MiB，请减少数量。")
                images.append((Path(path).name, image))
            self.accept(images)
        except (ValueError, OSError) as exc:
            self.notice.emit(str(exc))

    def accept(self, images, *, translate=False, silent=False):
        try:
            new = [(label, verified(img)) for label, img in images]
            if len(new) > MAX_IMAGES or sum(img.sizeInBytes() for _, img in new) > MAX_BYTES:
                raise ValueError("一次最多接收 8 张图片、合计 192 MiB。")
        except ValueError as exc:
            self._recover(str(exc))
            return
        self.images = new
        self.restore = False
        self.translate_capture = False
        if not silent:
            self.window.reveal()
        self.changed.emit(len(new))
        label, image = images[-1]
        self.notice.emit(f"已接收 {label} · {image.width()} × {image.height()} 像素")
        self.accepted.emit([img for _, img in images], translate, silent)

    def clear(self):
        self.cleared.emit()
        self.images.clear()
        self.changed.emit(0)
        self.notice.emit("输入图片已清空。")

    def preview(self):
        if not self.images:
            return
        dialog = QDialog(self.window)
        dialog.setWindowTitle("输入图片预览")
        dialog.resize(740, 550)
        layout = QVBoxLayout(dialog)
        listing, preview = QListWidget(dialog), QLabel(dialog)
        listing.setMaximumHeight(105)
        preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(listing)
        layout.addWidget(preview, 1)
        for source, image in self.images:
            listing.addItem(f"{source} · {image.width()} × {image.height()} px")

        def show(index):
            if 0 <= index < len(self.images):
                img = self.images[index][1]
                preview.setPixmap(QPixmap.fromImage(img.scaled(690, 420, Qt.AspectRatioMode.KeepAspectRatio,
                                                                Qt.TransformationMode.SmoothTransformation)))

        listing.currentRowChanged.connect(show)
        listing.setCurrentRow(len(self.images) - 1)
        dialog.exec()
