"""Actual Windows capture and GPU inference without showing the result window."""
from ctypes import wintypes
from pathlib import Path
import tempfile

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel

from app.capture.windows import USER, typed
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


def main():
    app = QApplication([])
    foreground = typed(USER, "GetForegroundWindow", wintypes.HWND)
    position = QCursor.pos()
    with tempfile.TemporaryDirectory(dir="work") as folder:
        settings = Settings(Path(folder) / "settings.json")
        assert not settings.value.silent_capture
        settings.save(silent_capture=True, auto_copy=False, device="gpu", translate_source="en")
        assert Settings(settings.path).value.silent_capture
        window = MainWindow(settings, app_icon())
        assert window.tray is not None
        board = QLabel("The document is ready.\nThis machine works offline.")
        board.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        board.setStyleSheet("background: white; color: black; font: bold 32px 'Segoe UI'; padding: 22px")
        board.setGeometry(140, 140, 520, 200)
        sequence = USER.GetClipboardSequenceNumber()
        try:
            window.ocr.notice.connect(lambda value: print(value, flush=True))
            window.translator.notice.connect(lambda value: print(value, flush=True))
            board.show()
            board.raise_()
            board.activateWindow()
            assert QTest.qWaitForWindowExposed(board, 3000)
            QTest.qWait(170)
            board_was_foreground = foreground() == int(board.winId())
            window.inputs.screen(translate=True)
            until(app, lambda: window.inputs.region is not None, "no real overlay")
            overlay = window.inputs.region.views[0]
            assert QTest.qWaitForWindowExposed(overlay, 3000)
            p, q = QPoint(146, 146), QPoint(651, 328)
            QCursor.setPos(overlay.mapToGlobal(p))
            QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=p)
            QCursor.setPos(overlay.mapToGlobal(q))
            QTest.mouseMove(overlay, q)
            QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=q)
            assert window.inputs.region is None and window.ocr.request.silent and not window.isVisible()
            until(app, lambda: window.ocr.request is None, "OCR did not finish", 95)
            assert window.last_result, window.state_label.text()
            assert "document is ready" in window.source.toPlainText().lower()
            until(app, lambda: bool(window.translation.toPlainText()) or window.translator.current is None,
                  "translation did not finish", 45)
            assert window.last_result["device"] == "gpu" and window.last_result["silent"]
            assert "离线" in window.translation.toPlainText()
            assert foreground() != int(window.winId()) and not window.isVisible()
            if board_was_foreground:
                assert foreground() == int(board.winId())
            assert USER.GetClipboardSequenceNumber() == sequence
            assert window.history.load(window.last_result["id"])["translation"]
            print("PASS native drag release → real GPU OCR + offline translation, main never shown or foreground")

            window.inputs.screen()
            until(app, lambda: window.inputs.region is not None, "no cancel overlay")
            QTest.keyClick(window.inputs.region.views[0], Qt.Key.Key_Escape)
            assert window.inputs.region is None and not window.isVisible()
            assert USER.GetClipboardSequenceNumber() == sequence
            window.reveal()
            assert window.isVisible() and window.ocr.request is None
            print("PASS Esc cancels overlay, clipboard untouched, results available on explicit reveal")
        finally:
            window.cleanup()
            window.hide()
            board.close()
            QCursor.setPos(position)


if __name__ == "__main__":
    main()
