"""Per-monitor overlays, with selection and output in native desktop pixels."""
from dataclasses import dataclass

from PySide6.QtCore import QObject, QPoint, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen
from PySide6.QtWidgets import QWidget

from app.capture.windows import MAX_PIXELS, monitor_rects, pointer


@dataclass
class Frame:
    screen: object
    box: QRect
    image: QImage


def all_screens(current=False):
    monitors = monitor_rects()
    screens = QGuiApplication.screens()
    # Qt may expose the EDID model name instead of a Win32 DISPLAY name.
    # On Windows Qt scales screen sizes but leaves their top-left positions in desktop pixels.
    by_origin = {box[:2]: box for box in monitors.values()}
    def screen_box(screen):
        return monitors.get(screen.name().casefold()) or by_origin.get(
            (screen.geometry().x(), screen.geometry().y()))
    if current:
        p = QPoint(*pointer())
        screens = [s for s in screens if (r := screen_box(s)) and QRect(*r).contains(p)]
        if not screens:
            raise OSError("鼠标所在的显示器不可用。")
        screens = screens[:1]
    if not screens:
        raise OSError("没有可截图的显示器。")
    monitor_boxes = [screen_box(screen) for screen in screens]
    if not all(monitor_boxes):
        raise OSError("显示器布局正在变更，请重试。")
    if sum(rect[2] * rect[3] for rect in monitor_boxes) > 64_000_000:
        raise OSError("屏幕快照合计超过 6400 万像素。")
    frames = []
    for screen, rect in zip(screens, monitor_boxes):
        box = QRect(*rect)
        if box.width() * box.height() > MAX_PIXELS:
            raise OSError("单屏超过截图像素限制。")
        image = screen.grabWindow(0).toImage()
        image.setDevicePixelRatio(1.0)
        if image.isNull() or image.size() != box.size():
            raise OSError("屏幕帧尺寸与 Windows 物理显示器不一致，请重新截图。")
        frames.append(Frame(screen, box, image))
    return frames


def compose(frames, selection):
    if selection.isEmpty() or selection.width() * selection.height() > MAX_PIXELS:
        raise ValueError("选区为空或超过 3200 万像素。")
    if not any(f.box.intersects(selection) for f in frames):
        raise ValueError("选区不包含可用屏幕。")
    image = QImage(selection.size(), QImage.Format.Format_RGB32)
    if image.isNull():
        raise OSError("无法分配截图缓冲。")
    image.fill(Qt.GlobalColor.white)
    with QPainter(image) as painter:
        for frame in frames:
            area = selection.intersected(frame.box)
            if not area.isEmpty():
                painter.drawImage(area.topLeft() - selection.topLeft(), frame.image,
                                  area.translated(-frame.box.topLeft()))
    return image


def between(p, q):
    return QRect(min(p.x(), q.x()), min(p.y(), q.y()),
                 abs(p.x() - q.x()) + 1, abs(p.y() - q.y()) + 1)


class Region(QObject):
    completed = Signal(QImage)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, frames, parent=None, *, confirm_manually=False):
        super().__init__(parent)
        self.frames = frames
        self.confirm_manually = confirm_manually
        self.views = [Overlay(self, f) for f in frames]
        self.box = QRect()
        self.anchor = None
        self.cursor = None
        self.closed = False
        self.bounds = QRect(frames[0].box)
        for f in frames[1:]:
            self.bounds = self.bounds.united(f.box)

    def open(self):
        app = QGuiApplication.instance()
        app.screenAdded.connect(self.cancel)
        app.screenRemoved.connect(self.cancel)
        p = QPoint(*pointer())
        active = self.views[0]
        for view in self.views:
            view.frame.screen.geometryChanged.connect(self.cancel)
            view.frame.screen.logicalDotsPerInchChanged.connect(self.cancel)
            view.show()
            if view.frame.box.contains(p):
                active = view
        active.raise_()
        active.activateWindow()
        active.setFocus()
        if active.windowHandle():
            active.windowHandle().requestActivate()

    def press(self, p, tolerance):
        self.anchor = p
        self.original = QRect(self.box)
        if not self.box.isEmpty() and self.box.adjusted(
                -tolerance, -tolerance, tolerance, tolerance).contains(p):
            b = self.box
            # Only activate the nearest edge on each axis (tiny selections included).
            self.xedge = min((abs(b.left()-p.x()), -1), (abs(b.right()-p.x()), 1))
            self.yedge = min((abs(b.top()-p.y()), -1), (abs(b.bottom()-p.y()), 1))
            self.edges = tuple(side if distance <= tolerance else 0 for distance, side in (self.xedge, self.yedge))
            self.mode = "resize" if any(self.edges) else "move"
        else:
            self.mode = "new"
            self.box = between(p, p)
        self.move(p)

    def move(self, p):
        p = QPoint(min(max(p.x(), self.bounds.left()), self.bounds.right()),
                   min(max(p.y(), self.bounds.top()), self.bounds.bottom()))
        self.cursor = p
        if self.anchor is not None:
            if self.mode == "new":
                self.box = between(self.anchor, p)
            elif self.mode == "move":
                new = self.original.translated(p - self.anchor)
                new.moveLeft(max(self.bounds.left(), min(new.left(), self.bounds.right() - new.width() + 1)))
                new.moveTop(max(self.bounds.top(), min(new.top(), self.bounds.bottom() - new.height() + 1)))
                self.box = new
            else:
                b, (x, y) = self.original, self.edges
                self.box = between(QPoint(p.x() if x < 0 else b.left(), p.y() if y < 0 else b.top()),
                                   QPoint(p.x() if x > 0 else b.right(), p.y() if y > 0 else b.bottom()))
        for view in self.views:
            view.update()

    def release(self, p):
        if self.anchor is not None:
            self.move(p)
            self.anchor = None
            if not self.confirm_manually:
                self.confirm()

    def _close(self):
        if self.closed:
            return False
        self.closed = True
        app = QGuiApplication.instance()
        for signal in (app.screenAdded, app.screenRemoved):
            try:
                signal.disconnect(self.cancel)
            except RuntimeError:
                pass
        for view in self.views:
            screen = view.frame.screen
            for name in ("geometryChanged", "logicalDotsPerInchChanged"):
                try:
                    getattr(screen, name).disconnect(self.cancel)
                except RuntimeError:
                    pass
            view.hide()
            view.deleteLater()
        self.views.clear()
        return True

    def cancel(self, *_):
        if self._close():
            self.cancelled.emit()

    def confirm(self):
        if self.closed or self.box.width() < 2 or self.box.height() < 2:
            return
        try:
            image = compose(self.frames, self.box)
        except (ValueError, OSError) as exc:
            if self._close():
                self.failed.emit(str(exc))
            return
        if self._close():
            self.completed.emit(image)


class Overlay(QWidget):
    def __init__(self, session, frame):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowStaysOnTopHint)
        self.session, self.frame = session, frame
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setAccessibleName("截图遮罩，" + ("拖动框选，Enter 确认" if session.confirm_manually
                                                  else "拖动框选，松开提交") + "，Esc 取消")
        self.winId()
        self.windowHandle().setScreen(frame.screen)
        self.setGeometry(frame.screen.geometry())

    def pos_px(self):
        return QPoint(*pointer())

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.session.press(self.pos_px(), round(7 * self.devicePixelRatioF()))
        elif event.button() == Qt.MouseButton.RightButton:
            self.session.cancel()

    def mouseMoveEvent(self, event):
        self.session.move(self.pos_px())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.session.release(self.pos_px())

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.session.cancel()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.session.confirm()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        self.session.cancel()
        event.accept()

    def paintEvent(self, _):
        b, img = self.frame.box, self.frame.image
        dx, dy = self.width() / b.width(), self.height() / b.height()

        def logical(rect):
            return QRectF((rect.x() - b.x()) * dx, (rect.y() - b.y()) * dy,
                          rect.width() * dx, rect.height() * dy)

        with QPainter(self) as p:
            p.drawImage(self.rect(), img)
            p.fillRect(self.rect(), QColor(0, 0, 0, 135))
            if not self.session.box.isEmpty():
                area = self.session.box.intersected(b)
                if not area.isEmpty():
                    p.drawImage(logical(area), img, QRectF(area.translated(-b.topLeft())))
                p.setPen(QPen(QColor("#80e5ca"), 2))
                p.drawRect(logical(self.session.box))
            message = ("拖动框选 / 拖边调整 · Enter 确认" if self.session.confirm_manually
                       else "拖动框选 · 松开即提交") + " · Esc 取消"
            if not self.session.box.isEmpty():
                message += f"  |  {self.session.box.width()} × {self.session.box.height()} px"
            badge = QRect(12, 12, p.fontMetrics().horizontalAdvance(message) + 24, 32)
            p.fillRect(badge, QColor("#142527"))
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, message)
            cursor = self.session.cursor
            if cursor is not None and b.contains(cursor):
                sample = QRect(cursor.x() - 6 - b.x(), cursor.y() - 6 - b.y(), 13, 13)
                src = sample.intersected(img.rect())
                cx, cy = round((cursor.x()-b.x())*dx), round((cursor.y()-b.y())*dy)
                size = 104
                x = max(0, min(cx + 22 if cx + size + 30 < self.width() else cx - size - 22,
                               self.width() - size))
                y = max(0, min(cy + 22 if cy + size + 30 < self.height() else cy - size - 22,
                               self.height() - size))
                outer = QRect(x, y, size, size)
                p.fillRect(outer, QColor("#142527"))
                target = QRect(x+(src.x()-sample.x())*8, y+(src.y()-sample.y())*8,
                               src.width()*8, src.height()*8)
                p.drawImage(target, img, src)
                p.setPen(QPen(QColor("#80e5ca"), 1))
                p.drawRect(outer.adjusted(0, 0, -1, -1))
                p.drawLine(x+size//2, y+size//2-8, x+size//2, y+size//2+8)
                p.drawLine(x+size//2-8, y+size//2, x+size//2+8, y+size//2)
