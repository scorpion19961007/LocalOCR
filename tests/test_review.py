"""Exercise actual review tools and enhancement through local PaddleOCR."""
from pathlib import Path
import tempfile

from PySide6.QtCore import QRect
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from app.ui.editor import TO_FULL, TO_HALF, edit, map_chinese
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]


def main():
    app = QApplication(["test_review"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
        prefs = Settings(Path(scratch) / "settings.json")
        prefs.save(auto_copy=False, history_enabled=False, device="gpu")
        win = MainWindow(prefs, app_icon())
        win.show()
        try:
            assert map_chinese("繁體測試", False) == "繁体测试"
            assert map_chinese("简体测试", True) == "簡體測試"
            win.source.setPlainText("Shift 123!")
            edit(win.source, lambda s: s.translate(TO_FULL))
            assert win.source.toPlainText() == "Ｓｈｉｆｔ　１２３！"
            win.source.undo()
            assert win.source.toPlainText() == "Shift 123!"
            assert "Ａ　１２".translate(TO_HALF) == "A 12"
            print("PASS native simplified/traditional, ASCII width and undo through editor", flush=True)

            win.inputs.files([str(ROOT / "work" / "samples" / "general_ocr_002.png")])
            until(app, lambda: win.last_result is not None, "ordinary confidence run timed out", 90)
            assert win.last_result["lines"], "Paddle did not supply confidences"
            below = sum(score < 0.8 for _, score in win.last_result["lines"])
            marked = len(win.source.extraSelections())
            assert marked > 0 and marked <= below
            win.source.insertPlainText("human edit")
            assert not win.source.extraSelections()
            print(f"PASS actual Paddle confidences: {marked} low-confidence lines highlighted; edits clear stale marks", flush=True)

            tilted = QImage(760, 320, QImage.Format.Format_RGB32)
            tilted.fill(QColor("white"))
            with QPainter(tilted) as p:
                p.translate(60, 18)
                p.rotate(5)
                p.setPen(QColor("#303030"))
                p.setFont(QFont("Arial", 25))
                p.drawText(QRect(14, 30, 585, 54), 0, "Quality inspection records")
                p.drawText(QRect(14, 115, 585, 54), 0, "The report is ready for review.")
                for y in (22, 100, 188, 230):
                    p.drawLine(7, y, 640, y)
            keep = tilted.copy()
            before = win.last_result["id"]
            prefs.save(enhance_scans=True)
            win.inputs.accept([("倾斜测试图", tilted)])
            until(app, lambda: win.last_result["id"] != before, "enhanced OCR did not complete", 90)
            recognized = win.source.toPlainText().casefold()
            assert "inspection records" in recognized and "ready for review" in recognized, recognized
            assert win.inputs.images[0][1] == keep
            print("PASS actual 5° rotated image with enhancement enabled; original pixels retained", flush=True)
        finally:
            win.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
