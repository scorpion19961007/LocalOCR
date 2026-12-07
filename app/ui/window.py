"""Native two-pane Local OCR desktop workspace."""
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPixmap, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout,
    QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QMainWindow, QMessageBox, QPlainTextEdit,
    QPushButton, QSplitter, QStyle, QTextEdit, QVBoxLayout, QWidget,
)

from app import startup
from app.settings import DEVICES, ENGINES, OCR_IDLE_MINUTES, THEMES
from app.capture.inputs import Inputs
from app.documents.service import Export
from app.glossary import STARTER, Terms, parse
from app.hotkeys import DEFAULTS, LABELS, HotkeyEdit, Hotkeys
from app.history import History
from app.ocr.catalog import inventory, resolved_cache, runtime_for
from app.ocr.clipboard import publish
from app.ocr.session import OCR
from app.paths import BUNDLE, plain_python
from app.system import install_tray
from app.ui.models import Models
from app.ui.history import DB_ERRORS, HistoryDialog
from app.ui.editor import menu as editor_menu
from app.ui.translation import api_settings
from app.translation.config import OFFLINE_SOURCES, OPPOSITE, SOURCES, TARGETS
from app.translation.controller import Translation
from app.translation.math_text import formula_spans
from app.workers.tasks import State, Tasks

MODEL_HINTS = {
    "ocr": "普通文字 · 截图与图片",
    "structure": "结构识别 · 表格与报告",
    "vl": "文档理解 · 图文与公式",
}


def app_icon():
    icon = QIcon(str(BUNDLE / "resources" / "LocalOCR.ico"))
    if icon.isNull():
        return QApplication.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView)
    return icon


def combo_from(choices, selected, parent):
    combo = QComboBox(parent)
    for key, label in choices.items():
        combo.addItem(label, key)
    combo.setCurrentIndex(combo.findData(selected))
    return combo


class SourceEditor(QPlainTextEdit):
    image_pasted = Signal(QImage)
    files_dropped = Signal(list)

    def canInsertFromMimeData(self, mime):
        return mime.hasImage() or bool(mime.hasUrls() and all(url.isLocalFile() for url in mime.urls())) or super().canInsertFromMimeData(mime)

    def insertFromMimeData(self, mime):
        if mime.hasImage():
            data = mime.imageData()
            if isinstance(data, QPixmap):
                data = data.toImage()
            self.image_pasted.emit(data if isinstance(data, QImage) else QImage())
        elif mime.hasUrls() and all(url.isLocalFile() for url in mime.urls()):
            self.files_dropped.emit([url.toLocalFile() for url in mime.urls()])
        else:
            super().insertFromMimeData(mime)


class MainWindow(QMainWindow):
    def __init__(self, settings, icon):
        super().__init__()
        self.settings = settings
        self.history = History(settings.path.with_suffix(".history.sqlite3"))
        self.history_ref = self.translation_ref = None
        self.translation_snapshot = None
        self.tasks = Tasks(self)
        self.tasks.changed.connect(self._task_changed)
        self.inputs = Inputs(self)
        self.ocr = OCR(self)
        self.ocr.set_idle_minutes(settings.value.ocr_idle_minutes)
        self.inputs.capture_active.connect(self.ocr.set_capture_active)
        self.warm_timer = QTimer(self, singleShot=True)
        self.warm_timer.setInterval(150)
        self.warm_timer.timeout.connect(self._preload_if_installed)
        self.translator = Translation(self)
        self.translation_assets = Tasks(self)
        self.exporter = Export(self)
        self.translate_after_ocr = None
        self.last_result = None
        self.publishing = False
        self.setWindowTitle("Local OCR")
        self.setWindowIcon(icon)
        self.setMinimumSize(780, 510)
        self.resize(996, 624)
        self.setFont(QApplication.font())
        self._exiting = False

        body = QWidget()
        body.setObjectName("workspace")
        self.setCentralWidget(body)
        outer = QVBoxLayout(body)
        outer.setContentsMargins(26, 22, 26, 18)
        outer.setSpacing(14)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(2)
        title = QLabel("Local OCR", objectName="brand")
        subtitle = QLabel("本地识别工作台", objectName="muted")
        titles.addWidget(title)
        titles.addWidget(subtitle)
        head.addLayout(titles, 1)
        history_button = QPushButton("历史")
        history_button.clicked.connect(self.open_history)
        head.addWidget(history_button)
        export_button = QPushButton("导出")
        export_button.clicked.connect(self._choose_export)
        head.addWidget(export_button)
        settings_button = QPushButton("设置")
        settings_button.clicked.connect(self.open_settings)
        head.addWidget(settings_button)
        outer.addLayout(head)

        bar = QHBoxLayout()
        bar.setSpacing(10)
        model_label = QLabel("识别模型")
        self.model = combo_from(ENGINES, settings.value.model, body)
        model_label.setBuddy(self.model)
        self.model.setAccessibleName("识别模型")
        self.model.setMinimumWidth(168)
        self.model.currentIndexChanged.connect(self._model_changed)
        self.model_hint = QLabel(MODEL_HINTS[settings.value.model], objectName="muted")
        bar.addWidget(model_label)
        bar.addWidget(self.model)
        bar.addWidget(self.model_hint, 1)
        gpu_missing = runtime_for("gpu") is None
        self.device = combo_from(DEVICES, "auto" if gpu_missing and settings.value.device == "gpu"
                                 else settings.value.device, body)
        if gpu_missing:
            gpu_option = self.device.model().item(self.device.findData("gpu"))
            gpu_option.setEnabled(False)
            gpu_option.setToolTip("尚未安装可选 GPU 运行组件；请先使用自动或 CPU。")
        self.device.setAccessibleName("识别设备")
        self.device.currentIndexChanged.connect(self._device_changed)
        bar.addWidget(self.device)
        phase = QLabel("离线识别", objectName="phase")
        bar.addWidget(phase)
        outer.addLayout(bar)

        capture = QHBoxLayout()
        for label, slot in (
            ("区域截图", self.inputs.screen),
            ("全屏截图", lambda: self.inputs.screen(False)),
            ("窗口截图", self.inputs.choose_window),
            ("导入图片", self.inputs.choose_files),
            ("剪贴板图片", self.inputs.clipboard),
        ):
            button = QPushButton(label)
            if label == "区域截图":
                button.setToolTip("点击后拖动鼠标框选文字，再松开鼠标提交。")
            button.clicked.connect(lambda _checked=False, run=slot: run())
            capture.addWidget(button)
        capture.addStretch(1)
        self.preview_button = QPushButton("预览 0")
        self.preview_button.setEnabled(False)
        self.preview_button.clicked.connect(self.inputs.preview)
        capture.addWidget(self.preview_button)
        clear = QPushButton("清空图片")
        clear.clicked.connect(self.inputs.clear)
        capture.addWidget(clear)
        self.inputs.changed.connect(lambda count: self._input_count(count))
        outer.addLayout(capture)

        engine_actions = QHBoxLayout()
        self.run_button = QPushButton("识别当前图片")
        self.run_button.setEnabled(False)
        self.run_button.clicked.connect(
            lambda: self._submit([img for _, img in self.inputs.images]))
        engine_actions.addWidget(self.run_button)
        preload = QPushButton("预加载模型")
        preload.clicked.connect(self.preload)
        engine_actions.addWidget(preload)
        release = QPushButton("释放模型")
        release.clicked.connect(self._release)
        engine_actions.addWidget(release)
        models = QPushButton("模型管理")
        models.clicked.connect(self._models)
        engine_actions.addWidget(models)
        pdf = QPushButton("扫描 PDF")
        pdf.clicked.connect(self._choose_pdf)
        engine_actions.addWidget(pdf)
        self.restore_result = QPushButton("恢复原始识别")
        self.restore_result.setEnabled(False)
        self.restore_result.clicked.connect(self._restore_text)
        engine_actions.addWidget(self.restore_result)
        engine_actions.addStretch(1)
        pin = QCheckBox("置顶")
        pin.toggled.connect(self._set_top)
        engine_actions.addWidget(pin)
        outer.addLayout(engine_actions)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(12)
        self.splitter.setChildrenCollapsible(False)
        self.source, left = self._editor_panel(
            "识别原文", "可编辑", "可编辑文字，也可粘贴图片或拖入图片文件。", False
        )
        self.translation, right = self._editor_panel(
            "翻译结果", "只读", "可翻译全文或选中文本；默认使用离线模型。", True
        )
        self.splitter.addWidget(left)
        self.splitter.addWidget(right)
        self.splitter.setSizes([1, 1])
        outer.addWidget(self.splitter, 1)

        translate_bar = QHBoxLayout()
        self.translate_backend = combo_from(
            {"offline": "离线翻译", "api": "联网翻译"}, settings.value.translate_backend, body)
        self.translate_backend.setAccessibleName("翻译方式")
        self.translate_backend.activated.connect(self._translation_options_changed)
        self.translate_source = QComboBox()
        self.translate_source.setAccessibleName("翻译源语言")
        self.translate_source.activated.connect(self._translation_options_changed)
        self.translate_target = QComboBox()
        self.translate_target.setAccessibleName("翻译目标语言")
        self.translate_target.activated.connect(self._translation_options_changed)
        self._populate_languages()
        for widget in (self.translate_backend, self.translate_source, self.translate_target):
            translate_bar.addWidget(widget)
        for caption, action in (("翻译全文", lambda: self._translate_text(False)),
                                ("翻译选中", lambda: self._translate_text(True)),
                                ("联网设置", self._configure_api)):
            button = QPushButton(caption)
            button.clicked.connect(lambda _checked=False, run=action: run())
            translate_bar.addWidget(button)
        self.copy_translation = QPushButton("复制译文")
        self.copy_translation.setEnabled(False)
        self.copy_translation.clicked.connect(self._copy_translation)
        translate_bar.addWidget(self.copy_translation)
        translate_bar.addStretch(1)
        outer.addLayout(translate_bar)

        self.translation_status = QLabel("离线模型：中文 ↔ 英语", objectName="muted")
        self.translation_status.setWordWrap(True)
        outer.addWidget(self.translation_status)
        self.translate_timer = QTimer(self, singleShot=True)
        self.translate_timer.timeout.connect(lambda: self._translate_text(False, force_offline=True))
        self.translator.notice.connect(self.translation_status.setText)
        self.translator.result.connect(self._apply_translation)
        self.translation_assets.succeeded.connect(
            lambda _job, _data: self.translation_status.setText("离线翻译模型已校验就绪。"))
        self.translation_assets.failed.connect(lambda _job, _error: self.translation_status.setText(
            "模型准备失败；请检查下载网络、目录权限和 SHA-256 校验。"))

        foot = QHBoxLayout()
        self.state_label = QLabel(settings.error or "就绪 · 请截图或导入图片", objectName="muted")
        self.state_label.setWordWrap(True)
        self.count_label = QLabel("0 字符", objectName="muted")
        foot.addWidget(self.state_label, 1)
        foot.addWidget(self.count_label)
        outer.addLayout(foot)
        self.source.textChanged.connect(self._count)
        self.source.textChanged.connect(self._source_changed)
        self.source.image_pasted.connect(lambda image: self.inputs.accept([("粘贴图片", image)]) if not self.inputs.busy() else None)
        self.source.files_dropped.connect(self.inputs.files)
        self.inputs.notice.connect(self.state_label.setText)
        self.inputs.accepted.connect(self._auto_submit)
        self.inputs.cleared.connect(lambda: self.ocr.cancel(quiet=True))
        self.ocr.notice.connect(self.state_label.setText)
        self.exporter.notice.connect(self.state_label.setText)
        self.ocr.result.connect(self._apply_result)
        self.escape = QShortcut(QKeySequence("Esc"), self)
        self.escape.activated.connect(self.cancel_current)
        self.translate_shortcut = QShortcut(QKeySequence("Ctrl+Return"), self)
        self.translate_shortcut.activated.connect(lambda: self._translate_text(False))
        self.tray = install_tray(self, icon)
        app = QApplication.instance()
        self.hotkeys = Hotkeys(app, self._hotkey)
        startup_errors = self.hotkeys.startup(settings.value.hotkeys)
        if gpu_missing and settings.value.device == "gpu":
            startup_errors.insert(0, "找不到 GPU 组件，普通和结构识别使用自动设备。")
        if startup_errors:
            self.state_label.setText("；".join(startup_errors) + " 可在设置中修改。")
        app.aboutToQuit.connect(self.cleanup)
        app.styleHints().colorSchemeChanged.connect(self._render_theme)
        self.apply_theme(settings.value.theme)
        if settings.value.preload:
            QTimer.singleShot(0, lambda: self.preload() if self.ocr.request is None else None)

    def _editor_panel(self, title, tag, empty, read_only):
        panel = QFrame(objectName="panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(17, 15, 17, 13)
        layout.setSpacing(12)
        header = QHBoxLayout()
        header.addWidget(QLabel(title, objectName="paneTitle"), 1)
        header.addWidget(QLabel(tag, objectName="muted"))
        layout.addLayout(header)
        editor = QPlainTextEdit(panel) if read_only else SourceEditor(panel)
        editor.setAccessibleName(title)
        editor.setPlaceholderText(empty)
        editor.setReadOnly(read_only)
        editor.setTabChangesFocus(True)
        editor.setFrameShape(QFrame.Shape.NoFrame)
        if not read_only:
            text_tools = QPushButton("文本工具")
            text_tools.setMenu(editor_menu(editor))
            header.addWidget(text_tools)
        layout.addWidget(editor, 1)
        return editor, panel

    def _count(self):
        self.count_label.setText(f"{len(self.source.toPlainText())} 字符")

    def _input_count(self, count):
        self.preview_button.setText(f"预览 {count}")
        self.preview_button.setEnabled(bool(count))
        self.run_button.setEnabled(bool(count))

    def _source_changed(self):
        self.translation_ref = None
        self.translation_snapshot = None
        if not self.publishing:
            self.history_ref = None
            self.source.setExtraSelections([])
        self.translate_timer.stop()
        self.translator.cancel(quiet=True)
        self.translation.clear()
        self.copy_translation.setEnabled(False)
        self.translation_status.setText("原文已更新 · 尚未翻译")
        if not self.publishing and self.ocr.request is not None and not self.ocr.request.preloading:
            self.ocr.cancel()
        if not self.publishing:
            self._schedule_translation()

    def _auto_submit(self, images, translate=False, silent=False):
        if self.settings.value.auto_ocr or translate:
            self.translate_timer.stop()
            self.translator.cancel(quiet=True)
            self._submit(images, silent=silent)
            if translate and self.ocr.request:
                self.translate_after_ocr = self.ocr.request.token
        else:
            self.state_label.setText("已接收截图或图片；自动识别已关闭，请点击「识别当前图片」。")

    def _ocr_mode(self, prefer):
        if prefer.device == "gpu" and not runtime_for("gpu") and prefer.model != "vl":
            return "auto"
        return prefer.device

    def _submit(self, images, *, silent=False):
        self.warm_timer.stop()
        prefer = self.settings.value
        self.ocr.submit(images, prefer.model, self._ocr_mode(prefer), resolved_cache(prefer.model_cache, self.settings.path),
                        enhance=prefer.enhance_scans, silent=silent)

    def preload(self):
        self.warm_timer.stop()
        if self.ocr.request is not None:
            return
        prefer = self.settings.value
        self.ocr.submit([], prefer.model, self._ocr_mode(prefer), resolved_cache(prefer.model_cache, self.settings.path),
                        preload=True, enhance=prefer.enhance_scans)

    def _preload_if_installed(self):
        prefer = self.settings.value
        cache = resolved_cache(prefer.model_cache, self.settings.path)
        if self.ocr.request is not None:
            return
        try:
            if all(ready for _, ready, _ in inventory(cache, prefer.model)):
                self.preload()
            else:
                self.state_label.setText("当前模型尚未就绪；请在「模型管理」下载或校验。")
        except (OSError, ValueError, KeyError):
            self.state_label.setText("无法检查模型文件；可在「模型管理」中校验。")

    def _prepare_switched_model(self):
        self.warm_timer.stop()
        prefer = self.settings.value
        cache = resolved_cache(prefer.model_cache, self.settings.path)
        if self.ocr.matches(prefer.model, self._ocr_mode(prefer), cache):
            self.state_label.setText("实际识别设备未变，继续使用已加载的模型。")
            return
        self.ocr.release()
        if self.settings.value.warm_on_switch:
            self.state_label.setText("准备在后台预热已下载的模型…")
            self.warm_timer.start()
        else:
            self.state_label.setText("已保存识别设置；模型将在下次识别时加载。")

    def _choose_pdf(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "逐页识别扫描 PDF", "", "PDF (*.pdf)")
        if paths:
            self._submit_pdf(paths)

    def _submit_pdf(self, paths):
        if self.inputs.busy():
            self.state_label.setText("请先结束当前截图。")
            return
        if not 1 <= len(paths) <= 10 or any(len(str(p)) > 1000 for p in paths):
            self.state_label.setText("每批可选 1–10 份 PDF，路径过长时请移动文件。")
            return
        prefer = self.settings.value
        self.warm_timer.stop()
        files = tuple(Path(p).absolute() for p in paths)
        self.ocr.submit([], prefer.model, self._ocr_mode(prefer), resolved_cache(prefer.model_cache, self.settings.path),
                        pdfs=files, enhance=prefer.enhance_scans)

    def _set_top(self, enabled):
        visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, enabled)
        if visible:
            self.show()

    def _marks(self, result):
        document = self.source.document()
        position, marks = 0, []
        for label, score in result.get("lines", []):
            cursor = document.find(label, position)
            if cursor.isNull():
                continue
            position = cursor.selectionEnd()
            if score < 0.8 and len(marks) < 500:
                item = QTextEdit.ExtraSelection()
                item.cursor = cursor
                item.format.setBackground(QColor("#f4d2d0"))
                item.format.setForeground(QColor("#682f2b"))
                marks.append(item)
        self.source.setExtraSelections(marks)
        self.source.setToolTip("红色：模型置信度低于 0.8，请对照原图校对。" if marks else "")

    def _choose_export(self):
        if not self.source.toPlainText().strip() and not self.translation.toPlainText().strip():
            self.state_label.setText("没有可导出的文字。")
            return
        filters = {"文本 (*.txt)": ".txt", "Word (*.docx)": ".docx", "Excel (*.xlsx)": ".xlsx"}
        filename, selected = QFileDialog.getSaveFileName(
            self, "导出当前文字与可用表格", "LocalOCR", ";;".join(filters))
        if filename:
            filepath = Path(filename)
            if not filepath.suffix:
                filepath = filepath.with_suffix(filters.get(selected, ".txt"))
                if filepath.exists() and QMessageBox.question(self, "替换文件",
                        f"已存在 {filepath.name}，覆盖它？") != QMessageBox.StandardButton.Yes:
                    return
            self._export_file(filepath)

    def _export_file(self, filepath):
        source = self.source.toPlainText()
        matching = self.last_result and source == self.last_result.get("display")
        tables = self.last_result["tables"] if matching else []
        try:
            self.exporter.start(filepath, {"source": source, "translation": self.translation.toPlainText(),
                                           "tables": tables})
        except (ValueError, RuntimeError, OSError) as exc:
            self.state_label.setText(f"导出未完成：{exc}")

    def _release(self):
        self.warm_timer.stop()
        self.ocr.release()
        self.state_label.setText("已请求释放 OCR 进程；原文保留。")

    def _models(self):
        self.warm_timer.stop()
        self.ocr.release()
        Models(self).exec()

    def cancel_current(self, hide_result=True):
        self.warm_timer.stop()
        if self.inputs.busy():
            self.inputs.cancel()
        elif self.ocr.request is not None:
            self.ocr.cancel()
        elif self.translator.current is not None or self.translate_timer.isActive():
            self.translate_timer.stop()
            self.translator.cancel()
        elif hide_result and self.tray is not None and self.last_result is not None:
            self.hide()

    def _set_text(self, text):
        self.publishing = True
        try:
            self.source.setPlainText(text)
        finally:
            self.publishing = False

    def _apply_result(self, result):
        text = result["text"]
        raw_text = text
        term_error = ""
        if result["engine"] == "ocr" and self.settings.value.glossary:
            fixes = Terms(parse(self.settings.value.glossary)[0])
            try:
                text = fixes.replace(text)
                if text != raw_text:
                    rich = [{"text": fixes.replace(block["text"])} for block in result["rich"]]
                    result["lines"] = [(label, score) for label, score in result["lines"] if fixes.replace(label) == label]
                    result["rich"] = rich
            except ValueError as exc:
                text, term_error = raw_text, f" · {exc}"
        result["original"] = raw_text
        result["display"] = text
        self.last_result = result
        self._set_text(text)
        self._marks(result)
        self.history_ref = None
        saved = ""
        if self.settings.value.history_enabled:
            try:
                self.history.add(result, text)
                self.history_ref = (result["id"], text)
                saved = " · 已存本地历史"
            except DB_ERRORS:
                saved = " · 历史未保存，可手动导出"
        self.restore_result.setEnabled(True)
        copied = ""
        if self.settings.value.auto_copy and self.settings.value.copy_mode == "source":
            copied = " · 已复制" if publish(
                text, result["tables"] if self.settings.value.copy_tables else (),
                result["rich"]) else " · 剪贴板未接收，原文已保留"
        if not result["silent"] and not self.inputs.busy():
            self.reveal()
        self.state_label.setText(f"{ENGINES[result['engine']]} · {result['device'].upper()} · "
                                 f"共 {result['total_ms']/1000:.2f} 秒（推理 {result['infer_ms']/1000:.2f} 秒）{copied}{saved}" +
                                 (" · 已按词库校正" if text != raw_text else "") +
                                 term_error +
                                 (" · 自动回退" if result["fallback"] else ""))
        if self.translate_after_ocr == result["id"]:
            self.translate_after_ocr = None
            self._translate_snapshot(text, "截图", force_offline=True)
        else:
            self._schedule_translation()

    def _populate_languages(self):
        offline = self.translate_backend.currentData() == "offline"
        prefer = self.settings.value
        for box, choices, value in (
            (self.translate_source, OFFLINE_SOURCES if offline else SOURCES, prefer.translate_source),
            (self.translate_target, TARGETS, prefer.translate_target),
        ):
            box.clear()
            for key, label in choices.items():
                box.addItem(label, key)
            box.setCurrentIndex(max(0, box.findData(value)))
        self._show_target_language()

    def _show_target_language(self):
        offline = self.translate_backend.currentData() == "offline"
        self.translate_target.setEnabled(not offline)
        if offline:
            key = OPPOSITE[self.translate_source.currentData()]
            self.translate_target.clear()
            self.translate_target.addItem("自动反向" if key == "auto" else TARGETS[key], key)

    def _translation_options_changed(self):
        self.translate_timer.stop()
        self.translator.cancel(quiet=True)
        self.translation.clear()
        self.copy_translation.setEnabled(False)
        prefer = self.settings.value
        backend = self.translate_backend.currentData()
        try:
            if backend != prefer.translate_backend:
                self.settings.save(translate_backend=backend)
                self._populate_languages()
            elif backend == "offline":
                self.settings.save(translate_source=self.translate_source.currentData())
                self._show_target_language()
            else:
                self.settings.save(translate_source=self.translate_source.currentData(),
                                   translate_target=self.translate_target.currentData())
        except (OSError, ValueError) as exc:
            self.translation_status.setText(f"翻译选项未保存：{exc}")
            return
        self.translation_status.setText("已切换翻译选项。联网只在启用后手动发送。")

    def _schedule_translation(self):
        if self.settings.value.auto_translate and self.source.toPlainText().strip():
            self.translate_timer.start(550)

    def _translate_text(self, selected, force_offline=False):
        whole = self.source.toPlainText()
        if not selected:
            self._translate_snapshot(whole, "全文", force_offline=force_offline)
            return
        cursor = self.source.textCursor()
        text = cursor.selectedText().replace("\u2029", "\n")
        # Qt positions count UTF-16; obtain the prefix as text before slicing
        # formula spans in Python (e.g. emoji before a selection).
        prefix = QTextCursor(cursor.document())
        prefix.setPosition(cursor.selectionStart(), QTextCursor.MoveMode.KeepAnchor)
        start = len(prefix.selectedText())
        end = start + len(text)
        ranges = [(max(left, start) - start, min(right, end) - start)
                  for left, right in formula_spans(whole, self._recognized_formula_ranges(whole))
                  if left < end and right > start]
        self._translate_snapshot(text, "选中", force_offline=force_offline, formula_ranges=ranges)

    def _recognized_formula_ranges(self, text):
        if not self.last_result or text != self.last_result.get("display"):
            return ()
        ranges, offset = [], 0
        for block in self.last_result.get("rich", ()):
            fragment = block.get("text")
            if not fragment:
                continue
            pos = text.find(fragment, offset)
            if pos >= 0:
                offset = pos + len(fragment)
                if block.get("formula"):
                    ranges.append((pos, offset))
        return ranges

    def _translate_snapshot(self, text, label, *, force_offline=False, formula_ranges=None):
        self.translate_timer.stop()
        prefer = self.settings.value
        backend = "offline" if force_offline else self.translate_backend.currentData()
        source = self.translate_source.currentData()
        target = self.translate_target.currentData()
        if backend == "offline":
            source = "auto" if force_offline else source if source in OFFLINE_SOURCES else "auto"
            target = OPPOSITE[source]
        self.translation.clear()
        self.copy_translation.setEnabled(False)
        self.translation_ref = (self.history_ref if prefer.history_enabled and self.history_ref and
                                label != "选中" and self.history_ref[1] == text else None)
        self.translation_snapshot = text
        self.translator.submit(text, source, target, backend, label, prefer,
                               self._recognized_formula_ranges(text) if formula_ranges is None else formula_ranges)

    def _apply_translation(self, text, label):
        self.translation.setPlainText(text)
        self.copy_translation.setEnabled(True)
        self.translation_status.setText(label)
        ref, self.translation_ref = self.translation_ref, None
        source, self.translation_snapshot = self.translation_snapshot, None
        if ref and self.settings.value.history_enabled and ref == self.history_ref:
            try:
                self.history.translate(*ref, text)
            except DB_ERRORS:
                self.translation_status.setText(label + " · 译文未保存到历史")
        prefer = self.settings.value
        if prefer.auto_copy and prefer.copy_mode in {"translation", "both"}:
            payload = f"{source}\n\n{text}" if prefer.copy_mode == "both" and source else text
            if publish(payload):
                self.translation_status.setText(self.translation_status.text() + " · 已复制")

    def open_history(self):
        dialog = HistoryDialog(self)
        if dialog.exec() and dialog.chosen:
            self._reopen_history(dialog.chosen)

    def _reopen_history(self, row):
        self.ocr.cancel(quiet=True)
        self.inputs.clear()
        self.translator.cancel(quiet=True)
        self.translate_timer.stop()
        self._set_text(row["source"])
        self.history_ref = (row["id"], row["source"])
        self.last_result = row | {"original": row["source"], "display": row["source"]}
        self._marks(self.last_result)
        self.restore_result.setEnabled(True)
        self.translation.setPlainText(row["translation"])
        self.copy_translation.setEnabled(bool(row["translation"]))
        self.translation_status.setText("历史译文" if row["translation"] else "该条记录没有译文")
        self.state_label.setText("已打开本地历史；未重新识别、复制或保存原图。")

    def _copy_translation(self):
        if self.translation.toPlainText():
            self.translation_status.setText("已复制译文。" if publish(self.translation.toPlainText())
                                            else "剪贴板未接收，译文已保留。")

    def _configure_api(self):
        self.translate_timer.stop()
        self.translator.cancel(quiet=True)
        api_settings(self)

    def _prepare_translation(self):
        if not self.translation_assets.available:
            self.translation_status.setText("正在准备离线模型。")
            return
        directions = {"中译英": "zh-en", "英译中": "en-zh"}
        pair, ok = QInputDialog.getItem(self, "准备离线翻译模型", "翻译方向", list(directions), 0, False)
        if not ok:
            return
        direction = directions[pair]
        choices = ["导入已下载的固定版本目录", "从固定来源下载（约 79 MiB）"]
        action, ok = QInputDialog.getItem(self, "准备离线翻译模型", "选择方式", choices, 0, False)
        if not ok:
            return
        if action == choices[0]:
            directory = QFileDialog.getExistingDirectory(self, "选择含模型文件的目录")
            if not directory:
                return
            source = ["--from-dir", directory]
        else:
            source = ["--download"]
        try:
            self.translation_assets.start(plain_python(),
                ["-I", "-S", Path(__file__).parents[1] / "translation" / "assets.py",
                 *source, "--direction", direction, "--destination", self.translator.model_directory_for(direction)],
                timeout_ms=300_000)
            self.translation_status.setText("正在准备并校验本地翻译模型…")
        except (OSError, RuntimeError) as exc:
            self.translation_status.setText(str(exc))

    def _restore_text(self):
        if self.last_result:
            self.ocr.cancel(quiet=True)
            self._set_text(self.last_result["original"])
            if self.source.toPlainText() == self.last_result.get("display"):
                self._marks(self.last_result)
            else:
                self.source.setExtraSelections([])
            if self.history_ref and self.history_ref[1] != self.source.toPlainText():
                self.history_ref = None
            self.state_label.setText("已恢复原始识别结果。")
            self._schedule_translation()

    def _device_changed(self):
        value = self.device.currentData()
        try:
            self.settings.save(device=value)
        except (OSError, ValueError) as exc:
            self.device.blockSignals(True)
            self.device.setCurrentIndex(self.device.findData(self.settings.value.device))
            self.device.blockSignals(False)
            self.state_label.setText(f"设备选择未保存：{exc}")
            return
        self._prepare_switched_model()

    def _hotkey(self, action):
        if QApplication.activeModalWidget() is not None:
            return
        if action == "show":
            self.inputs.cancel()
            self.show_workspace()
        elif action == "clipboard":
            self.inputs.clipboard()
        elif action == "translate":
            self.inputs.screen(translate=True)
        else:
            self.inputs.screen(region=action == "region")

    def _model_changed(self, _index):
        selection = self.model.currentData()
        try:
            if selection != self.settings.value.model:
                self.settings.save(model=selection)
        except OSError as exc:
            self.model.blockSignals(True)
            self.model.setCurrentIndex(self.model.findData(self.settings.value.model))
            self.model.blockSignals(False)
            self.state_label.setText(f"模型选择未保存：{exc}")
            return
        self.model_hint.setText(MODEL_HINTS[selection])
        self._prepare_switched_model()

    def apply_theme(self, mode):
        value = {
            "system": Qt.ColorScheme.Unknown,
            "light": Qt.ColorScheme.Light,
            "dark": Qt.ColorScheme.Dark,
        }[mode]
        QApplication.styleHints().setColorScheme(value)
        self._render_theme()

    def _render_theme(self, *_):
        dark = QApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        bg, panel, line, ink, dim, accent, badge = (
            ("#171c21", "#20272b", "#3a4648", "#eef5f3", "#a6b8b8", "#8de1d0", "#293f3b") if dark
            else ("#eff3f2", "#ffffff", "#c7d5d1", "#172c29", "#455e58", "#126c5d", "#dcefe8")
        )
        self.centralWidget().setStyleSheet(f"""
            QWidget#workspace {{ background: {bg}; }}
            QLabel {{ color: {ink}; font-size: 14px; }}
            QLabel#muted {{ color: {dim}; font-size: 13px; }}
            QLabel#brand {{ font-size: 31px; font-weight: 700; }}
            QLabel#paneTitle {{ font-size: 17px; font-weight: 650; }}
            QLabel#phase {{ color: {accent}; background: {badge}; padding: 4px 9px; border-radius: 6px; }}
            QFrame#panel {{ background: {panel}; border: 1px solid {line}; border-radius: 9px; }}
            QPlainTextEdit {{ color: {ink}; background: {panel}; font-size: 15px; }}
            QComboBox, QPushButton {{ color: {ink}; background: {panel}; border: 1px solid {line};
                border-radius: 6px; padding: 5px 11px; min-height: 21px; }}
            QComboBox:focus, QPushButton:focus, QComboBox:hover, QPushButton:hover
                {{ border-color: {accent}; }}
            QSplitter::handle {{ background: {bg}; }}
            QSplitter::handle:hover {{ background: {line}; }}
        """)

    def _edit_glossary(self, initial):
        dialog = QDialog(self)
        dialog.setWindowTitle("工程专业词库")
        dialog.resize(570, 330)
        layout = QVBoxLayout(dialog)
        hint = QLabel("每行：OCR 误读 | 标准词 | 简中译法。首尾可留空其一。"
                      "校正仅用于普通 OCR；译法仅用于离线英译简中。可用「恢复原文」撤销校正。")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        editor = QPlainTextEdit(initial)
        editor.setAccessibleName("工程专业词库条目")
        layout.addWidget(editor)
        starter = QPushButton("填入常用术语（仅空词库）")
        starter.setEnabled(not initial.strip())
        editor.textChanged.connect(lambda: starter.setEnabled(not editor.toPlainText().strip()))
        starter.clicked.connect(lambda: editor.setPlainText(STARTER))
        layout.addWidget(starter)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("确认")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")

        def accept():
            try:
                parse(editor.toPlainText())
            except ValueError as exc:
                QMessageBox.warning(dialog, "检查词库", str(exc))
                return
            dialog.accept()
        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return editor.toPlainText() if dialog.exec() else initial

    def open_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("Local OCR 设置")
        dialog.setMinimumWidth(340)
        form = QFormLayout(dialog)
        current = self.settings.value
        theme = combo_from(THEMES, current.theme, dialog)
        minimized = QCheckBox("启动后最小化到托盘")
        minimized.setChecked(current.start_minimized)
        form.addRow("界面主题", theme)
        form.addRow(minimized)
        boot = QCheckBox("开机自启（登录 Windows 后）")
        initial_boot = False
        try:
            boot.setEnabled(startup.command() is not None)
            initial_boot = startup.enabled()
        except OSError:
            boot.setEnabled(False)
        if not boot.isEnabled():
            boot.setToolTip("此开关用于已安装的程序，且需要能读取当前用户的启动设置。")
        boot.setChecked(initial_boot)
        form.addRow(boot)
        idle_time = combo_from(OCR_IDLE_MINUTES, current.ocr_idle_minutes, dialog)
        idle_time.setToolTip("托盘中也按此时间保留当前 OCR 模型；保留更久会多占用内存和显存。")
        form.addRow("空闲后释放识别模型", idle_time)
        options = {}
        for name, caption in (("auto_ocr", "选取图片后自动识别"), ("auto_copy", "结果有效时自动复制"),
                              ("silent_capture", "截图静默识别（不弹出主窗口）"),
                              ("copy_tables", "复制时保留表格格式"), ("preload", "启动时预加载当前识别模型"),
                              ("warm_on_switch", "切换本地模型或设备后后台预热"),
                              ("confirm_region", "框选后先调整，按 Enter 再识别"),
                              ("auto_translate", "原文更新后自动离线翻译"),
                              ("history_enabled", "在本机保存文字与译文历史（不含原图）"),
                              ("enhance_scans", "增强扫描图（轻度纠偏、降噪及对比度）")):
            check = options[name] = QCheckBox(caption)
            check.setChecked(getattr(current, name))
            form.addRow(check)
        copy_mode = combo_from({"source": "识别原文", "translation": "仅译文", "both": "原文和译文"},
                               current.copy_mode, dialog)
        form.addRow("自动复制内容", copy_mode)
        glossary = current.glossary

        def edit_terms():
            nonlocal glossary
            glossary = self._edit_glossary(glossary)
        terms = QPushButton("工程专业词库")
        terms.clicked.connect(edit_terms)
        form.addRow(terms)
        prepare_translator = QPushButton("准备离线翻译模型")
        prepare_translator.clicked.connect(lambda: (dialog.reject(), self._prepare_translation()))
        form.addRow(prepare_translator)
        hint = QLabel("点击输入框后可单按 F1–F11 或按组合键；单按 Delete 或 Backspace 清除。"
                      "已被其他软件占用的组合需换键。截图并翻译只调用离线模型。")
        hint.setWordWrap(True)
        form.addRow(hint)
        fields = {}
        for action, label in LABELS.items():
            field = fields[action] = HotkeyEdit(current.hotkeys[action])
            field.setAccessibleName(label + "快捷键")
            form.addRow(label, field)
        inactive = self.hotkeys.inactive()
        if inactive:
            note = QLabel("未注册：" + "、".join(inactive))
            note.setWordWrap(True)
            form.addRow(note)
        reset = QPushButton("恢复默认快捷键")
        reset.clicked.connect(lambda: [fields[action].setText(value) for action, value in DEFAULTS.items()])
        form.addRow(reset)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        def commit(keys):
            requested = boot.isChecked() if boot.isEnabled() and boot.isChecked() != initial_boot else None
            with startup.change(requested):
                self.settings.save(theme=theme.currentData(), start_minimized=minimized.isChecked(), hotkeys=keys,
                                   copy_mode=copy_mode.currentData(), glossary=glossary, ocr_idle_minutes=idle_time.currentData(),
                                   **{k: v.isChecked() for k, v in options.items()})

        def save():
            try:
                self.hotkeys.replace({name: field.text() for name, field in fields.items()}, commit)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(dialog, "设置未保存", str(exc))
                return
            self.apply_theme(self.settings.value.theme)
            if self.settings.value.ocr_idle_minutes != current.ocr_idle_minutes:
                self.ocr.set_idle_minutes(self.settings.value.ocr_idle_minutes)
            if not self.settings.value.auto_translate:
                self.translate_timer.stop()
            dialog.accept()
        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        self.hotkeys.suspend()
        try:
            dialog.exec()
        finally:
            errors = self.hotkeys.resume()
            if errors:
                self.state_label.setText("；".join(errors) + " 可在设置中修改。")

    def _task_changed(self, _job, state):
        self.state_label.setText({
            State.RUNNING: "后台任务正在运行", State.SUCCEEDED: "后台任务已完成",
            State.FAILED: "后台任务失败", State.CANCELLED: "后台任务已取消",
        }.get(state, "就绪"))

    def reveal(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def show_workspace(self):
        """Restore from the tray and start loading if the idle policy evicted the worker."""
        self.reveal()
        prefer = self.settings.value
        cache = resolved_cache(prefer.model_cache, self.settings.path)
        if (prefer.warm_on_switch and self.ocr.request is None and not self.warm_timer.isActive()
                and not self.ocr.matches(prefer.model, self._ocr_mode(prefer), cache)):
            self.warm_timer.start()

    def quit(self):
        self._exiting = True
        if self.tray:
            self.tray.hide()
        self.cleanup()
        QApplication.quit()

    def cleanup(self):
        self.warm_timer.stop()
        if self.hotkeys is not None:
            self.hotkeys.close()
            self.hotkeys = None
        self.inputs.close()
        self.ocr.close()
        self.translate_timer.stop()
        self.translator.shutdown()
        self.translation_assets.shutdown()
        self.exporter.close()

    def closeEvent(self, event):
        if self.tray is not None and not self._exiting:
            event.ignore()
            self.hide()
        else:
            event.accept()
            self.quit()
