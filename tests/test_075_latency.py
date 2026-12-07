"""Measure actual GPU OCR across tray idle, device selection, and capture priority."""
from contextlib import suppress
from pathlib import Path
import sys
import tempfile
import time

from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.hotkeys import DEFAULTS
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


def main():
    cache = Path(sys.argv[1]).resolve()
    wait_ms = int(sys.argv[2]) if len(sys.argv) > 2 else 123_000
    engine = sys.argv[3] if len(sys.argv) > 3 else "ocr"
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    sample, anchor = (("table_recognition.jpg", "CRUNCOVER") if engine == "vl"
                      else ("general_ocr_002.png", "BOARDINGPASS"))
    sample = (Path("work/samples") / sample).resolve()
    with tempfile.TemporaryDirectory(dir="work") as folder:
        settings = Settings(Path(folder) / "settings.json")
        settings.save(model=engine, device="auto", auto_copy=False, auto_translate=False, model_cache=str(cache),
                      hotkeys=dict.fromkeys(DEFAULTS, ""))
        assert Settings(settings.path).value.ocr_idle_minutes == 10
        window = MainWindow(settings, app_icon())
        assert window.tray
        results = []
        window.ocr.result.connect(results.append)

        def run():
            count = len(results) + 1
            window.inputs.files([str(sample)])
            until(app, lambda: len(results) == count or window.ocr.request is None, "no OCR result", 100)
            assert len(results) == count, window.state_label.text()
            data = results[-1]
            assert data["device"] == "gpu" and anchor in "".join(data["text"].upper().split()), data["text"][:150]
            return data["total_ms"]

        try:
            cold = run()
            pid = window.ocr.process.processId()
            assert window.ocr.idle.remainingTime() > 120_000
            window.close()
            assert not window.isVisible()
            start = time.monotonic()
            QTest.qWait(wait_ms)
            elapsed = time.monotonic() - start
            assert window.ocr.process.processId() == pid
            after_tray = run()
            assert window.ocr.process.processId() == pid
            print(f"PASS {engine} same worker after actual {elapsed:.1f}s in tray: cold={cold}ms tray={after_tray}ms", flush=True)

            window.device.setCurrentIndex(window.device.findData("gpu"))
            assert settings.value.device == "gpu" and window.ocr.process.processId() == pid
            switch_time = run()
            assert window.ocr.process.processId() == pid
            print(f"PASS Auto(GPU) → GPU reuses worker: {switch_time}ms", flush=True)
            if engine == "vl":
                return

            window._release()
            until(app, lambda: window.ocr.process is None, "manual release did not retire worker")
            window.inputs.capture_active.emit(True)
            window.preload()
            until(app, lambda: window.ocr.ready, "model cold load did not finish", 100)
            assert window.ocr.request.preloading and window.ocr.waiting is None and not window.ocr.warmed
            run()
            assert len(window.history.list()) == 4
            window.inputs.capture_active.emit(False)
            # The real user's clipboard can change during this two-minute test.
            # This fixture turns off auto-copy rather than asserting global state.
            assert not settings.value.auto_copy
            print("PASS active selection prioritizes real image over warmup, no extra history", flush=True)
        finally:
            with suppress(RuntimeError):
                window.cleanup()


if __name__ == "__main__":
    main()
