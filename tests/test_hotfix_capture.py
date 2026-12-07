"""Real Windows shortcut recording/dispatch and OCR using the migrated weights."""
from pathlib import Path
import tempfile

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QDialogButtonBox

from app.capture.windows import USER
from app.hotkeys import HotkeyEdit, chord
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_capture import machine_hotkey
from tests.test_desktop import until


def main():
    import sys
    cache = Path(sys.argv[1]).resolve()
    app = QApplication([])
    pos = QCursor.pos()
    clipboard_seq = USER.GetClipboardSequenceNumber()
    with tempfile.TemporaryDirectory(dir="work") as folder:
        settings = Settings(Path(folder) / "settings.json")
        settings.save(device="gpu", auto_copy=False, model_cache=str(cache))
        window = MainWindow(settings, app_icon())
        board = QLabel("The document is ready.\nThis machine works offline.")
        board.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint)
        board.setStyleSheet("background: white; color: black; font: bold 32px 'Segoe UI'; padding: 22px")
        board.setGeometry(140, 140, 520, 200)
        failure = []
        combo = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier

        def edit():
            dialog = QApplication.activeModalWidget()
            try:
                field = next(f for f in dialog.findChildren(HotkeyEdit) if f.accessibleName() == "区域截图快捷键")
                assert not window.hotkeys.bindings, "shortcuts not suspended while recording"
                field.setFocus()
                QTest.keyClick(field, Qt.Key.Key_Tab, Qt.KeyboardModifier.ControlModifier)
                assert field.text() == "Ctrl+Tab", field.text()
                QTest.keyClick(field, Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
                assert field.text() == "Ctrl+/", field.text()
                QTest.keyClick(field, Qt.Key.Key_Delete)
                assert not field.text()
                QTest.keyClick(field, Qt.Key.Key_Home, combo)
                assert field.text() == "Ctrl+Alt+Shift+Home", field.text()
                dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()
            except Exception as exc:
                failure.append(exc)
                dialog.reject()

        def finish_selection():
            until(app, lambda: window.inputs.region is not None, "no screenshot overlay")
            overlay = window.inputs.region.views[0]
            assert QTest.qWaitForWindowExposed(overlay, 3000)
            p, q = QPoint(146, 146), QPoint(651, 328)
            QCursor.setPos(overlay.mapToGlobal(p))
            QTest.mousePress(overlay, Qt.MouseButton.LeftButton, pos=p)
            QCursor.setPos(overlay.mapToGlobal(q))
            QTest.mouseMove(overlay, q)
            QTest.mouseRelease(overlay, Qt.MouseButton.LeftButton, pos=q)
            assert window.inputs.region is None

        try:
            window.show()
            QTimer.singleShot(0, edit)
            window.open_settings()
            assert not failure, failure
            recorded = Settings(settings.path).value.hotkeys["region"]
            assert recorded == "Ctrl+Alt+Shift+Home" and chord(recorded) in window.hotkeys.bindings
            print("PASS real settings dialog: Tab, slash, clear, Home combination, save and reload", flush=True)
            board.show()
            assert QTest.qWaitForWindowExposed(board, 3000)
            board.raise_()
            QTest.qWait(170)
            btn = next(b for b in window.findChildren(QPushButton) if b.text() == "区域截图")
            btn.click()
            finish_selection()
            until(app, lambda: window.ocr.request is None, "OCR timeout", 110)
            assert window.last_result and window.last_result["device"] == "gpu", window.state_label.text()
            assert "document is ready" in window.source.toPlainText().lower()
            print("PASS real region button + drag release + migrated weights + GPU writes source pane", flush=True)
            prior = window.last_result["id"]
            first = window.source.toPlainText()
            board.setText("The second sample is different.\nOnly this result belongs here.")
            QTest.qWait(160)
            machine_hotkey(chord(recorded))
            finish_selection()
            until(app, lambda: window.ocr.request is None, "hotkey OCR timeout", 45)
            second = window.source.toPlainText()
            assert window.last_result["id"] != prior and "second sample is different" in second.lower()
            assert "document is ready" not in second.lower() and "works offline" not in second.lower()
            assert len(window.inputs.images) == 1 and window.last_result["pages"] == 1
            assert window.history.load(prior)["source"] == first
            assert USER.GetClipboardSequenceNumber() == clipboard_seq
            print("PASS real native WM_HOTKEY starts OCR; only new text is shown, old result remains in history", flush=True)
        finally:
            window.cleanup()
            window.hide()
            board.close()
            QCursor.setPos(pos)


if __name__ == "__main__":
    main()
