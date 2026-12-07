"""Real recognition and translation leave only successful, version-aligned local history."""
from pathlib import Path
import sys
import tempfile
from subprocess import check_output

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.history import History
from app.settings import Settings
from app.ui.history import HistoryDialog
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]


def main():
    app = QApplication(["test_history"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
        prefs = Settings(Path(scratch) / "prefs.json")
        prefs.save(auto_copy=False, device="gpu", translate_source="en")
        win = MainWindow(prefs, app_icon())
        ready = QImage(740, 115, QImage.Format.Format_RGB32)
        ready.fill(QColor("white"))
        with QPainter(ready) as painter:
            painter.setFont(QFont("Arial", 22))
            painter.drawText(QRect(12, 15, 700, 70), 0, "The file is ready for offline processing.")
        win.show()
        try:
            win.inputs.accept([("测试图片", ready)])
            until(app, lambda: win.last_result is not None, win.state_label.text(), 100)
            identifier = win.last_result["id"]
            visible = win.source.toPlainText()
            assert "offline processing" in visible
            win._translate_text(False)
            until(app, lambda: win.translator.current is None, win.translation_status.text(), 20)
            saved = History(win.history.path).load(identifier)
            assert saved["source"] == visible and "离线" in saved["translation"]
            assert History(win.history.path).list("离线")[0]["id"] == identifier
            # Open the actual database from a new Python process, not just another connection.
            answer = check_output([sys.executable, "-c",
                "import sys,sqlite3; a=sqlite3.connect(sys.argv[1]); print(a.execute('select count(*) from result_history').fetchone()[0])",
                str(win.history.path)], timeout=10)
            assert answer.strip() == b"1"
            view = HistoryDialog(win)
            view.listing.setCurrentRow(0)
            view.show_record()
            assert "离线" in view.preview.toPlainText()
            if "--screenshot" in sys.argv:
                view.show()
                assert QTest.qWaitForWindowExposed(view, 3000)
                assert view.grab().save(str(ROOT / "outputs" / "LocalOCR-本地识别历史.png"))
            view.reopen()
            assert view.chosen["id"] == identifier
            win.source.setPlainText("new edits must not change saved recognition")
            win._reopen_history(view.chosen)
            assert win.source.toPlainText() == visible and win.translation.toPlainText() == saved["translation"]
            assert not win.inputs.images
            print("PASS real OCR and translation persist across process reopen; history search and dialog restore", flush=True)

            win.inputs.accept([("取消", ready)])
            win.ocr.cancel()
            until(app, lambda: win.ocr.process is None, "worker did not retire", 15)
            assert len(win.history.list()) == 1
            cache = prefs.value.model_cache
            prefs.save(model_cache=str(Path(scratch)/"missing"))
            win.inputs.accept([("缺失模型", ready)])
            until(app, lambda: win.ocr.request is None, win.state_label.text(), 25)
            assert len(win.history.list()) == 1
            prefs.save(history_enabled=False, model_cache=cache)
            before = win.last_result["id"]
            win.inputs.accept([("关闭历史", ready)])
            until(app, lambda: win.last_result["id"] != before, win.state_label.text(), 100)
            assert len(win.history.list()) == 1
            win.history.delete(identifier)
            assert not win.history.list()
            win.history.clear()
            print("PASS actual cancel/missing-weight/disabled workflows do not insert; delete and clear confirmed", flush=True)
        finally:
            win.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
