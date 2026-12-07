"""One reusable, cancellable OCR process, plus a bounded ordered batch."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import time
from uuid import uuid4

from PySide6.QtCore import QObject, QProcess, QTimer, Signal
from PySide6.QtGui import QImage

from app.ocr.catalog import runtime_for
from app.paths import start_process

MAX_REPLY = 8 * 2**20
PDF_MAX_BATCH = 200


@dataclass
class Batch:
    engine: str
    mode: str
    device: str
    cache: Path
    images: list
    preloading: bool = False
    token: str = field(default_factory=lambda: uuid4().hex)
    index: int = 0
    pages: list = field(default_factory=list)
    fallback: bool = False
    begun: float = field(default_factory=time.perf_counter)
    pdfs: tuple = ()
    pdf_document: int = 0
    pdf_page: int = 0
    collected_size: int = 0
    enhance: bool = False
    silent: bool = False

    @property
    def key(self):
        return self.engine, self.device, self.cache


class OCR(QObject):
    notice = Signal(str)
    active = Signal(bool)
    result = Signal(dict)
    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.request = None
        self.process = None
        self.key = None
        self.ready = False
        self.warmed = False
        self.warm_ok = False
        self.capture_active = False
        self.retiring = False
        self.waiting = None
        self.buffer = bytearray()
        self.closing = False
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(lambda: self._failure("timeout", "识别任务超时。"))
        self.idle = QTimer(self, singleShot=True)
        self.idle.timeout.connect(self._release_idle)
        self.idle_ms = 600_000

    @staticmethod
    def actual_device(mode):
        return ("gpu" if runtime_for("gpu") else "cpu") if mode == "auto" else mode

    def matches(self, engine, mode, cache):
        return not self.retiring and self.key == (engine, self.actual_device(mode), cache)

    def set_idle_minutes(self, minutes):
        self.idle_ms = minutes * 60_000
        self.idle.stop()
        self._arm_idle()

    def _arm_idle(self):
        if self.idle_ms and self.request is None and self.ready and not self.retiring and not self.capture_active:
            self.idle.start(self.idle_ms)

    def set_capture_active(self, active):
        self.capture_active = active
        if active:
            self.idle.stop()
        elif not self.closing:
            self._pump()
            self._arm_idle()

    def _release_idle(self):
        if self.request is None and not self.capture_active:
            self._retire()

    def submit(self, images, engine, mode, cache, *, preload=False, pdfs=(), enhance=False, silent=False):
        if self.closing or (not preload and not images and not pdfs):
            return
        existing = self.request
        device = self.actual_device(mode)
        # Never silently run the heaviest pipeline on CPU.
        if mode == "auto" and engine == "vl" and device == "cpu":
            self.notice.emit("自动模式未找到 GPU 环境。可显式选择 CPU 运行 VL。")
            return
        if existing and existing.preloading and not preload and existing.key == (engine, device, cache):
            existing.preloading = False
            existing.mode = mode
            existing.enhance = enhance
            existing.fallback = mode == "auto" and device == "cpu"
            existing.images = list(images)
            existing.pdfs = tuple(pdfs)
            existing.silent = silent
            existing.begun = time.perf_counter()
            self._pump()
            return
        if self.request:
            self.cancel(quiet=True)
        self.idle.stop()
        self.request = Batch(engine, mode, device, cache, list(images), preload,
                             pdfs=tuple(pdfs), enhance=enhance, silent=silent)
        self.request.fallback = mode == "auto" and device == "cpu"
        self.active.emit(True)
        self._pump()

    def _pump(self):
        batch = self.request
        if batch is None or self.retiring or self.closing:
            return
        if self.process is None:
            self._open(batch)
            return
        if self.key != batch.key:
            self._retire()
            return
        if not self.ready or self.waiting:
            return
        if batch.preloading:
            if self.warmed:
                self._done()
                self.notice.emit(f"模型已预热就绪 · {batch.device.upper()}" if self.warm_ok
                                 else "模型已加载；预热未完成，首次识别可能较慢。")
                return
            if self.capture_active:
                self.notice.emit("模型已加载，等待本次截图；优先识别所选区域。")
                return
            self.waiting = f"{batch.token}:warm"
            packet = json.dumps({"job": self.waiting, "warmup": True}).encode("ascii") + b"\n"
            self.notice.emit(f"正在后台预热模型 · {batch.device.upper()}（不写入识别结果）")
            self.deadline.start(240_000 if batch.device == "cpu" else 120_000)
            if self.process.write(packet) != len(packet):
                self._failure("backend", "无法启动后台预热。")
            return
        if batch.pdfs:
            if batch.pdf_document >= len(batch.pdfs):
                self._deliver(batch)
                return
            if batch.index >= PDF_MAX_BATCH:
                self._failure("pdf", f"单批 PDF 超过 {PDF_MAX_BATCH} 页，请分批处理。")
                return
            self.waiting = f"{batch.token}:{batch.index}"
            path = batch.pdfs[batch.pdf_document]
            packet = json.dumps({"job": self.waiting, "pdf": str(path), "page": batch.pdf_page, "enhance": batch.enhance},
                                ensure_ascii=False).encode("utf-8") + b"\n"
            self.notice.emit(f"正在处理 PDF {batch.pdf_document+1}/{len(batch.pdfs)} · 第 {batch.pdf_page+1} 页 · {batch.device.upper()}")
            self.deadline.start(240_000 if batch.device == "cpu" else 120_000)
            if self.process.write(packet) != len(packet):
                self._failure("backend", "无法启动 PDF 页处理。")
            return
        if batch.index == len(batch.images):
            self._deliver(batch)
            return
        img = batch.images[batch.index].convertToFormat(QImage.Format.Format_BGR888)
        if img.isNull():
            self._failure("input", "无法分配识别图片内存。")
            return
        self.waiting = f"{batch.token}:{batch.index}"
        packet = json.dumps({"job": self.waiting, "enhance": batch.enhance, "rows": img.height(),
                             "cols": img.width(), "stride": img.bytesPerLine()}).encode("ascii") + b"\n"
        self.notice.emit(f"正在识别第 {batch.index + 1}/{len(batch.images)} 张 · {batch.device.upper()}")
        self.deadline.start(240_000 if batch.device == "cpu" else 120_000)
        if self.process.write(packet) != len(packet) or self.process.write(bytes(img.constBits())) != img.sizeInBytes():
            self._failure("backend", "无法将图像送入识别进程。")

    def _open(self, batch):
        runtime = runtime_for(batch.device)
        if runtime is None:
            self._failure("backend", "未安装 GPU 组件；请选择 CPU，或先安装可选 GPU 组件。"
                          if batch.device == "gpu" else "未找到 CPU 运行环境，请修复安装。")
            return
        executable, venv = runtime
        proc = self.process = QProcess(self)
        self.key = batch.key
        self.ready = self.retiring = False
        self.warmed = self.warm_ok = False
        self.buffer.clear()
        proc.setProgram(str(executable))
        proc.setArguments(["-I", "-S", str(Path(__file__).with_name("worker.py")), batch.engine, batch.device,
                           str(batch.cache), str(venv)])
        proc.readyReadStandardOutput.connect(lambda: self._read(proc))
        # Raw Paddle diagnostics may contain source-derived values; don't save them.
        proc.readyReadStandardError.connect(proc.readAllStandardError)
        proc.finished.connect(lambda code, _status: self._exited(proc, code))
        proc.errorOccurred.connect(lambda error: self._exited(proc, -1)
                                   if error == QProcess.ProcessError.FailedToStart else None)
        self.deadline.start(90_000)
        self.notice.emit(f"正在加载本地模型 · {batch.device.upper()}" +
                         ("（GPU 不可用，已回退）" if batch.fallback else ""))
        start_process(proc)

    def _read(self, proc):
        if self.process is not proc:
            return
        raw = bytes(proc.readAllStandardOutput())
        if self.retiring:
            return
        self.buffer.extend(raw)
        while b"\n" in self.buffer and self.process is proc and not self.retiring:
            line, _, rest = self.buffer.partition(b"\n")
            self.buffer = bytearray(rest)
            if len(line) > MAX_REPLY:
                self._failure("protocol", "OCR 返回数据超过限制。")
                return
            try:
                message = json.loads(line)
                self._message(message)
            except (KeyError, TypeError, ValueError):
                self._failure("protocol", "OCR 进程返回了无效数据。")
        if len(self.buffer) > MAX_REPLY:
            self._failure("protocol", "OCR 返回数据超过限制。")

    def _message(self, payload):
        batch = self.request
        if batch is None:
            return
        kind = payload["type"]
        if kind == "ready":
            if self.ready or payload["device"] != ("gpu:0" if batch.device == "gpu" else "cpu"):
                raise ValueError("Unexpected device")
            self.deadline.stop()
            self.ready = True
            self._pump()
        elif kind == "warmed":
            if self.waiting != f"{batch.token}:warm" or payload.get("job") != self.waiting:
                raise ValueError("Unmatched warmup")
            self.deadline.stop()
            self.waiting = None
            self.warmed, self.warm_ok = True, payload.get("ok") is True
            self._pump()
        elif kind == "result":
            if not self.waiting or payload.get("job") != self.waiting:
                raise ValueError("Unmatched task")
            if not isinstance(payload["text"], str) or not isinstance(payload["tables"], list) or not isinstance(payload["rich"], list):
                raise ValueError("Bad result")
            self.deadline.stop()
            self.waiting = None
            self.warmed = self.warm_ok = True
            if batch.pdfs:
                total = payload.get("pdf_total")
                if type(total) is not int or not (batch.pdf_page < total <= PDF_MAX_BATCH):
                    raise ValueError("Invalid page count")
                payload["page_label"] = f"PDF {batch.pdf_document+1} · 第 {batch.pdf_page+1} 页"
                batch.pdf_page += 1
                if batch.pdf_page == total:
                    batch.pdf_document += 1
                    batch.pdf_page = 0
            batch.collected_size += len(payload["text"]) + sum(len(t) for t in payload["tables"])
            if batch.collected_size > 8 * 2**20:
                self._failure("protocol", "批次结果超过内存上限，请分批识别。")
                return
            batch.pages.append(payload)
            batch.index += 1
            self._pump()
        elif kind == "error":
            self._failure(str(payload["code"]), str(payload["message"]))
        else:
            raise ValueError("Unknown message")

    def _deliver(self, batch):
        valid = any(p["text"].strip() for p in batch.pages)
        def page_text(p):
            if "page_label" in p:
                return p["page_label"] + "\n" + (p["text"] if p["text"].strip() else "（未识别到文字）")
            return p["text"]
        text = "\n\n".join(page_text(p) for p in batch.pages if batch.pdfs or p["text"].strip())
        self._done()
        if not valid:
            self.notice.emit("未识别到文字；原文和剪贴板未修改。")
            return
        self.result.emit({"id": batch.token, "text": text,
                          "silent": batch.silent,
                          "device": batch.device, "engine": batch.engine, "fallback": batch.fallback,
                          "tables": [table for p in batch.pages for table in p["tables"]],
                          "lines": [line for p in batch.pages for line in p.get("lines", [])],
                          "rich": [block for p in batch.pages for block in (p["rich"] or [{"text": p["text"]}])],
                          "pages": len(batch.pages), "infer_ms": sum(p["ms"] for p in batch.pages),
                          "total_ms": round(1000 * (time.perf_counter() - batch.begun))})

    def _done(self):
        self.request = None
        self.waiting = None
        self.deadline.stop()
        self.active.emit(False)
        self._arm_idle()

    def _failure(self, code, text):
        batch = self.request
        if batch is None:
            return
        self.deadline.stop()
        self.waiting = None
        if code == "backend" and batch.mode == "auto" and batch.device == "gpu" and batch.engine != "vl" and runtime_for("cpu"):
            batch.device = "cpu"
            batch.pages.clear()
            batch.index = 0
            batch.pdf_document = batch.pdf_page = batch.collected_size = 0
            batch.fallback = True
            self.notice.emit(text + " 正在切换至 CPU。")
            if self.process:
                self._retire()
            else:
                self._pump()
            return
        if batch.pdfs and batch.pdf_document < len(batch.pdfs) and code in {"pdf", "timeout", "backend", "inference"}:
            text = f"{batch.pdfs[batch.pdf_document].name} · 第 {batch.pdf_page+1} 页：{text}"
        self._done()
        self._retire()
        self.notice.emit(text + " 原文和剪贴板未修改。")

    def cancel(self, quiet=False):
        if self.request is not None:
            self._done()
            self._retire()
            if not quiet:
                self.notice.emit("已取消识别；原文和剪贴板未修改。")

    def _retire(self):
        self.idle.stop()
        if self.process is not None and not self.retiring:
            self.retiring = True
            self.process.kill()

    def _exited(self, proc, code):
        if self.process is not proc:
            return
        if not self.retiring:
            self._read(proc)
        intended = self.retiring
        self.process = self.key = self.waiting = None
        self.ready = self.retiring = False
        self.buffer.clear()
        self.deadline.stop()
        self.idle.stop()
        proc.deleteLater()
        self.released.emit()
        if self.request:
            if intended:
                self._pump()
            else:
                self._failure("backend", f"OCR 进程异常退出（{code}）。")

    def release(self):
        self.cancel(quiet=True)
        self._retire()

    def close(self):
        self.closing = True
        self.release()
        if self.process:
            self.process.waitForFinished(1500)
