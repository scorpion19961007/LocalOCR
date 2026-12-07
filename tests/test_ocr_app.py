"""Actual local OCR through the Qt app/worker boundary on Windows."""
from pathlib import Path
import os
import re
import sys
import tempfile

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QWidget, QVBoxLayout

from app.capture import windows
from app.ocr.clipboard import content
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "work" / "samples"


def compact(s):
    return re.sub(r"\s+", "", s).upper()


def wait_for(app, win, number, results, max_seconds=90):
    until(app, lambda: len(results) >= number or win.ocr.request is None,
          "OCR did not finish: " + win.state_label.text(), max_seconds)
    assert len(results) >= number, win.state_label.text()
    result = results[number - 1]
    print(f"PASS {result['engine']} {result['device']}: {result['pages']} images, "
          f"infer={result['infer_ms']} ms overall={result['total_ms']} ms fallback={result['fallback']}", flush=True)
    return result


def select(combo, key):
    combo.setCurrentIndex(combo.findData(key))


def screen_case(app, win, results):
    board = QWidget()
    layout = QVBoxLayout(board)
    board.setWindowTitle("Local OCR test source")
    board.setGeometry(140, 140, 485, 215)
    board.setStyleSheet("background: white; color: black;")
    translate = "--translate-capture" in sys.argv
    sample = "The document is ready.\nThis machine works offline." if translate else "LOCAL OCR CHECK\nWINDOWS CAPTURE 5080"
    label = QLabel(sample)
    label.setStyleSheet("font: bold 34px 'Segoe UI';")
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(label)
    board.show()
    board.raise_()
    board.activateWindow()
    assert QTest.qWaitForWindowExposed(board, 3000)
    QTest.qWait(180)
    win.inputs.screen(translate=translate)
    until(app, lambda: win.inputs.region is not None, "no hardware overlay")
    overlay = win.inputs.region.views[0]
    assert QTest.qWaitForWindowExposed(overlay, 3000)
    p, q = QPoint(158, 162), QPoint(607, 334)
    QCursor.setPos(overlay.mapToGlobal(p))
    QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=p)
    QCursor.setPos(overlay.mapToGlobal(q))
    QTest.mouseMove(overlay, q)
    QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=q)
    assert win.inputs.region is None, "default release did not submit immediately"
    result = wait_for(app, win, 1, results)
    wanted = ["THEDOCUMENTISREADY", "THISMACHINEWORKSOFFLINE"] if translate else ["LOCALOCRCHECK", "WINDOWSCAPTURE5080"]
    assert wanted[0] in compact(result["text"]) and wanted[1] in compact(win.source.toPlainText()), result
    board.close()
    if translate:
        until(app, lambda: bool(win.translation.toPlainText()) or win.translator.current is None,
              "screenshot translation did not settle", 20)
        translated = win.translation.toPlainText()
        assert ("文件" in translated or "文档" in translated) and "离线" in translated, translated
        assert "离线" in win.translation_status.text() and "截图" in win.translation_status.text()
        app.processEvents()
        assert win.grab().save(str(ROOT / "outputs" / "LocalOCR-翻译阶段.png"))
        print("PASS native mouse release → real GPU OCR → actual offline Chinese translation")
    if "--screenshot" in sys.argv:
        win.reveal()
        app.processEvents()
        assert win.grab().save(str(ROOT / "outputs" / "LocalOCR-识别阶段.png"))
    return result


def main():
    app = QApplication(["test_ocr_app"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    original_mouse = QCursor.pos()
    clipboard_seq = windows.USER.GetClipboardSequenceNumber()
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
        settings = Settings(Path(scratch) / "settings.json")
        settings.save(device="gpu", auto_copy=False, translate_source="en")
        win = MainWindow(settings, app_icon())
        results = []
        win.ocr.result.connect(results.append)
        win.show()
        try:
            # Preload opens the real GPU process but does not publish or write clipboard.
            win.preload()
            until(app, lambda: win.ocr.ready and win.ocr.request is None, win.state_label.text(), 90)
            first_pid = win.ocr.process.processId()
            heartbeats = []
            heartbeat = QTimer(interval=25)
            heartbeat.timeout.connect(lambda: heartbeats.append(1))
            heartbeat.start()
            first = screen_case(app, win, results)
            assert win.ocr.process.processId() == first_pid and heartbeats
            assert first["device"] == "gpu"
            print("PASS real screenshot automatically reached editor; preloaded PID was reused")
            if "--capture-only" in sys.argv:
                heartbeat.stop()
                return 0
            win.source.setPlainText("手工修订")
            win.restore_result.click()
            assert compact(win.source.toPlainText()) == compact(first["text"])

            win.inputs.files([str(SAMPLES / "general_ocr_002.png")])
            second = wait_for(app, win, 2, results)
            source = compact(win.source.toPlainText())
            first_line = "THEDOCUMENTISREADY" if "--translate-capture" in sys.argv else "LOCALOCRCHECK"
            assert first_line not in source and "BOARDINGPASS" in source
            assert win.ocr.process.processId() == first_pid and second["pages"] == 1
            print("PASS warm worker, new batch replaces earlier result, and original-result restore")
            win.ocr.idle.start(35)
            until(app, lambda: win.ocr.process is None, "idle process did not exit")
            print("PASS actual idle timer retires model (shortened test interval)")

            # A real newly started Windows process is cancelled before startup completes.
            select(win.model, "structure")
            win.inputs.files([str(SAMPLES / "table_recognition.jpg")])
            until(app, lambda: win.ocr.process is not None and win.ocr.process.processId() > 0,
                  "recognition process was not started", 15)
            QTest.keyClick(win, Qt.Key.Key_Escape)
            until(app, lambda: win.ocr.process is None, "cancelled process did not exit")
            assert len(results) == 2 and compact(win.source.toPlainText()) == source
            assert windows.USER.GetClipboardSequenceNumber() == clipboard_seq
            print("PASS actual OCR Esc retires process and preserves editor/clipboard")

            win.inputs.files([str(SAMPLES / "table_recognition.jpg")])
            structure = wait_for(app, win, 3, results, 110)
            assert structure["engine"] == "structure" and 'colspan="4"' in structure["tables"][0]
            mime = content(structure["text"], structure["tables"], structure["rich"])
            assert mime.hasText() and mime.hasHtml() and 'colspan="4"' in mime.html()
            print("PASS real structured output and built-in table MIME")

            select(win.model, "vl")
            win.inputs.files([str(SAMPLES / "table_recognition.jpg")])
            vl = wait_for(app, win, 4, results, 110)
            assert vl["engine"] == "vl" and "CRUNCOVER" in compact(vl["text"]) and vl["tables"]
            assert vl["rich"][0]["text"] == "CRuncover"
            assert "CRuncover" in content(vl["text"], vl["tables"], vl["rich"]).html()

            # Exercise auto fallback with actual Paddle CUDA disabled for this process tree.
            select(win.model, "ocr")
            select(win.device, "auto")
            original = os.environ.get("CUDA_VISIBLE_DEVICES")
            os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
            try:
                win.inputs.files([str(SAMPLES / "general_ocr_002.png")])
                cpu = wait_for(app, win, 5, results, 120)
                assert cpu["device"] == "cpu" and cpu["fallback"] and "BOARDINGPASS" in compact(cpu["text"])
                select(win.device, "gpu")
                win.inputs.files([str(SAMPLES / "general_ocr_002.png")])
                until(app, lambda: win.ocr.request is None, "explicit GPU failure did not settle", 80)
                assert len(results) == 5 and "GPU" in win.state_label.text() and "失败" in win.state_label.text()
            finally:
                if original is None:
                    os.environ.pop("CUDA_VISIBLE_DEVICES", None)
                else:
                    os.environ["CUDA_VISIBLE_DEVICES"] = original
            print("PASS real auto CPU fallback; explicit GPU did not silently fall back")

            select(win.device, "cpu")
            settings.save(model_cache=str(Path(scratch) / "missing"))
            win.inputs.files([str(SAMPLES / "general_ocr_002.png")])
            until(app, lambda: win.ocr.request is None, "missing model did not settle", 15)
            assert "缺少或损坏" in win.state_label.text() and len(results) == 5
            settings.save(model_cache="")
            # A text modification while the real process starts must invalidate the pending result.
            win.inputs.files([str(SAMPLES / "general_ocr_002.png")])
            win.source.setPlainText("keep recent edits")
            until(app, lambda: win.ocr.process is None, "edited/retired worker did not exit")
            assert win.source.toPlainText() == "keep recent edits" and len(results) == 5
            assert windows.USER.GetClipboardSequenceNumber() == clipboard_seq
            win.inputs.files([str(SAMPLES / "general_ocr_002.png")])
            until(app, lambda: win.ocr.process is not None and win.ocr.process.processId() > 0,
                  "could not start crash test process")
            win.ocr.process.kill()
            until(app, lambda: win.ocr.process is None, "crashed worker was not collected")
            assert "异常退出" in win.state_label.text() and len(results) == 5
            assert win.source.toPlainText() == "keep recent edits"
            assert "paddle" not in sys.modules
            heartbeat.stop()
            print("PASS missing weights, recent edits, worker crash, clipboard preservation and no Paddle in UI")
        finally:
            QCursor.setPos(original_mouse)
            win.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
