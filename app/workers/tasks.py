"""Single active desktop subprocess; cancellation invalidates publication immediately."""
from enum import StrEnum
from uuid import uuid4

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from app.paths import start_process


class State(StrEnum):
    IDLE = "idle"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Tasks(QObject):
    changed = Signal(str, str)
    succeeded = Signal(str, bytes)
    failed = Signal(str, str)
    retired = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.state = State.IDLE
        self.task_id = None
        self._process = None

    def _change(self, task_id, state):
        self.state = state
        self.changed.emit(task_id, state.value)

    @property
    def available(self):
        return self._process is None

    def start(self, program, arguments=(), timeout_ms=60_000, *, input_bytes=None):
        if self._process is not None:
            raise RuntimeError("上一任务尚未退出。")
        if timeout_ms <= 0:
            raise ValueError("timeout must be positive")
        job = self.task_id = uuid4().hex
        proc = self._process = QProcess(self)
        timer = QTimer(proc)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._stop(job, proc, "任务超时"))
        proc.finished.connect(lambda code, status: self._finished(job, proc, code, status))
        proc.errorOccurred.connect(lambda error: self._process_error(job, proc, error))
        if input_bytes is not None:
            proc.started.connect(lambda: self._send(job, proc, input_bytes))
        proc.setProgram(str(program))
        proc.setArguments([str(arg) for arg in arguments])
        timer.start(timeout_ms)
        self.state = State.RUNNING
        start_process(proc)
        if self.state == State.RUNNING:
            self.changed.emit(job, State.RUNNING.value)
        return job

    def _send(self, job, proc, payload):
        if not self.is_current(job):
            return
        if proc.write(payload) != len(payload):
            self._stop(job, proc, "向后台进程发送请求失败。")
        else:
            proc.closeWriteChannel()

    def is_current(self, task_id):
        return self.task_id == task_id and self.state in (State.RUNNING, State.SUCCEEDED)

    def cancel(self):
        if self.state == State.RUNNING and self._process is not None:
            self._stop(self.task_id, self._process)

    def _stop(self, job, proc, error=None):
        if self.task_id != job or self.state != State.RUNNING:
            return
        self.task_id = None
        self._change(job, State.FAILED if error else State.CANCELLED)
        proc.kill()
        if error:
            self.failed.emit(job, error)

    def _process_error(self, job, proc, error):
        if error == QProcess.ProcessError.FailedToStart:
            self._finish(job, proc, proc.errorString())

    def _finished(self, job, proc, code, status):
        normal = code == 0 and status == QProcess.ExitStatus.NormalExit
        detail = "" if normal else (
            bytes(proc.readAllStandardError()).decode("utf-8", errors="replace").strip()[-2000:]
            or f"任务进程异常退出（退出码 {code}）。"
        )
        self._finish(job, proc, detail)

    def _finish(self, job, proc, error):
        if self._process is not proc:
            return
        self._process = None
        data = bytes(proc.readAllStandardOutput())
        proc.deleteLater()
        if not self.is_current(job):
            self.retired.emit()
            return
        self._change(job, State.FAILED if error else State.SUCCEEDED)
        if self.task_id == job:
            if error:
                self.failed.emit(job, error)
            else:
                self.succeeded.emit(job, data)
        self.retired.emit()

    def shutdown(self):
        self.cancel()
        if self._process is not None:
            self._process.waitForFinished(1500)
