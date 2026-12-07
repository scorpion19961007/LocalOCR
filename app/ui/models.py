"""Frame-safe model status and explicit management dialog."""
import json
from pathlib import Path
import shutil
import tempfile

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QVBoxLayout,
)

from app.ocr.catalog import ROOT, RELEASES, inventory, resolved_cache
from app.paths import plain_python, start_process
from app.settings import ENGINES


class Models(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("离线模型管理")
        self.setMinimumWidth(540)
        self.proc = None
        self.scratch = None
        self.actions = []
        self.engine = QComboBox()
        for key, label in ENGINES.items():
            self.engine.addItem(label, key)
        self.engine.setCurrentIndex(self.engine.findData(window.settings.value.model))
        self.path = QLabel()
        self.path.setWordWrap(True)
        self.path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.status = QLabel("仅在点击下载并确认后访问官方模型站点。")
        self.status.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.hide()
        form = QFormLayout()
        form.addRow("模型", self.engine)
        form.addRow("当前目录", self.path)
        form.addRow("已固定版本", self.info)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        row = QHBoxLayout()
        for text, callback in (("选择目录", self.choose), ("恢复默认目录", lambda: self.change_path("")),
                               ("校验", lambda: self.run("verify")),
                               ("下载 / 修复", lambda: self.run("install")),
                               ("删除所选模型", lambda: self.run("delete"))):
            button = QPushButton(text)
            button.clicked.connect(callback)
            self.actions.append(button)
            row.addWidget(button)
        layout.addLayout(row)
        layout.addWidget(self.status)
        layout.addWidget(self.bar)
        done = QPushButton("关闭")
        done.clicked.connect(self.reject)
        layout.addWidget(done, alignment=Qt.AlignmentFlag.AlignRight)
        self.engine.currentIndexChanged.connect(self.refresh)
        self.refresh()

    @property
    def cache(self):
        return resolved_cache(self.window.settings.value.model_cache, self.window.settings.path)

    def refresh(self):
        key = self.engine.currentData()
        self.path.setText(str(self.cache))
        try:
            group = inventory(self.cache, key)
            available = sum(ok for _, ok, _ in group)
            total = sum(size for _, _, size in group) / 2**20
            self.info.setText(f"{RELEASES[key]} · {total:.1f} MiB · 已就绪 {available}/{len(group)}（按文件大小初检）")
        except (ValueError, OSError, KeyError):
            self.info.setText("无法读取模型清单。")

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, "选择本地模型缓存目录", str(self.cache))
        if path:
            self.change_path(path)

    def change_path(self, path):
        try:
            self.window.settings.save(model_cache=path)
        except (OSError, ValueError) as exc:
            self.status.setText(f"目录未保存：{exc}")
            return
        self.refresh()

    def run(self, action):
        if self.proc or self.window.ocr.process is not None:
            self.status.setText("请等待旧的模型进程释放后重试。")
            return
        key = self.engine.currentData()
        if action in {"install", "delete"}:
            description = ("仅从官方站点下载清单版本，文件可能较大。确认？" if action == "install"
                           else "删除当前目录中该管线的固定模型文件？")
            if QMessageBox.question(self, "离线模型管理", description) != QMessageBox.StandardButton.Yes:
                return
        cache = self.cache
        try:
            exe = plain_python()
            cache.mkdir(parents=True, exist_ok=True)
            self.scratch = Path(tempfile.mkdtemp(dir=cache, prefix=".localocr-stage-"))
        except OSError as exc:
            self.status.setText(f"无法写入模型目录：{exc}")
            return
        proc = self.proc = QProcess(self)
        proc.setProgram(str(exe))
        proc.setArguments(["-I", "-S", str(ROOT / "app" / "ocr" / "model_tool.py"),
                           action, key, str(cache), str(self.scratch)])
        proc.readyReadStandardOutput.connect(self._read)
        proc.readyReadStandardError.connect(proc.readAllStandardError)
        proc.finished.connect(self._finished)
        proc.errorOccurred.connect(lambda e: self._finished(-1) if e == QProcess.ProcessError.FailedToStart else None)
        self.buffer = b""
        self.final = False
        self.bar.setRange(0, 0)
        self.bar.show()
        self.engine.setEnabled(False)
        for button in self.actions:
            button.setEnabled(False)
        self.status.setText("模型操作进行中…")
        start_process(proc)

    def _read(self):
        if not self.proc:
            return
        self.buffer += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self.buffer:
            line, _, self.buffer = self.buffer.partition(b"\n")
            try:
                info = json.loads(line)
                self.status.setText(info["text"])
                progress = info.get("percent")
                self.bar.setRange(0, 100 if isinstance(progress, int) else 0)
                if isinstance(progress, int):
                    self.bar.setValue(progress)
                self.final = info["status"] in ("ok", "error")
            except (ValueError, KeyError, TypeError):
                pass

    def _finished(self, code, _reason=None):
        if self.proc is None:
            return
        self._read()
        if not self.final:
            self.status.setText(f"模型进程退出（{code}）。")
        self.proc.deleteLater()
        self.proc = None
        if self.scratch:
            shutil.rmtree(self.scratch, ignore_errors=True)
        self.scratch = None
        self.engine.setEnabled(True)
        for button in self.actions:
            button.setEnabled(True)
        self.bar.hide()
        self.refresh()

    def reject(self):
        if self.proc:
            self.status.setText("模型操作正在进行；结束后可关闭此窗口。")
            return
        super().reject()
