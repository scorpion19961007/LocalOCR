"""Background export in the existing CPU runtime."""
import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QObject, Signal

from app.ocr.catalog import runtime_for
from app.workers.tasks import Tasks


class Export(QObject):
    notice = Signal(str)
    finished = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.tasks = Tasks(self)
        self.tasks.succeeded.connect(lambda _job, _data: self._done(True, "已成功导出。"))
        self.tasks.failed.connect(lambda _job, error: self._done(False, error))
        self.temp = None

    def start(self, destination, payload):
        if not self.tasks.available:
            raise RuntimeError("正在导出，请等待当前任务结束。")
        executable = runtime_for("cpu")
        if executable is None:
            raise OSError("本项目的 CPU 文档运行环境未安装。")
        exe, venv = executable
        path = Path(destination).absolute()
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        if len(data) > 48 * 2**20:
            raise ValueError("导出内容过大。")
        fd, name = tempfile.mkstemp(prefix=".localocr-export-", suffix=".tmp", dir=path.parent)
        os.close(fd)
        try:
            self.temp = Path(name)
            self.tasks.start(exe, ["-I", "-S", Path(__file__).with_name("export.py"), venv, path, self.temp],
                             timeout_ms=90_000, input_bytes=data)
        except (ValueError, RuntimeError):
            self._cleanup()
            raise
        self.notice.emit("正在写入导出文件…")

    def _cleanup(self):
        temp, self.temp = self.temp, None
        if temp:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass

    def _done(self, ok, text):
        self._cleanup()
        self.notice.emit(text)
        self.finished.emit(ok)

    def close(self):
        self.tasks.shutdown()
        self._cleanup()
