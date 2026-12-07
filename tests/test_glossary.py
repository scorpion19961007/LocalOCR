"""Compare actual OCR / MarianMT with and without rules on NASA engineering text."""
from pathlib import Path
import tempfile

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QPlainTextEdit, QPushButton

from app.glossary import Terms, parse
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


# https://www.nasa.gov/centers-and-facilities/white-sands/certified-valve-repair-facility/
ROWS = ("We are capable of verifying flow capabilities",
        "of pressure relief valves up to 1000 scfm.")
RULES = "pressure relief valves | Pressure Relief Valves | 压力泄放阀"


def save_from_dialog(window):
    def fill_terms():
        dialog = QApplication.activeModalWidget()
        dialog.findChild(QPlainTextEdit).setPlainText(RULES)
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()

    def open_terms():
        dialog = QApplication.activeModalWidget()
        QTimer.singleShot(0, fill_terms)
        next(button for button in dialog.findChildren(QPushButton) if button.text() == "工程专业词库").click()
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

    QTimer.singleShot(0, open_terms)
    window.open_settings()


def main():
    fixes = Terms(parse("PRV | Relief valve | 泄压阀\nPRV inlet | inlet valve | 进口阀")[0])
    assert fixes.replace("PRV inlet / PRV12 / PRV") == "inlet valve / PRV12 / Relief valve"
    try:
        parse("PRV | valve | 泄压阀\nprv | pump | 泵")
    except ValueError:
        pass
    else:
        raise AssertionError("conflicting alias accepted")

    app = QApplication([])
    with tempfile.TemporaryDirectory(dir="work") as folder:
        settings = Settings(Path(folder) / "settings.json")
        settings.save(device="gpu", auto_copy=False, translate_source="en")
        window = MainWindow(settings, app_icon())
        image = Path(folder) / "nasa.png"
        sample = QImage(1260, 195, QImage.Format.Format_RGB32)
        sample.fill(Qt.GlobalColor.white)
        with QPainter(sample) as painter:
            font = QFont("Segoe UI")
            font.setPixelSize(42)
            painter.setFont(font)
            for n, row in enumerate(ROWS):
                painter.drawText(32, 65 + n * 65, row)
        assert sample.save(str(image))
        try:
            window.inputs.files([str(image)])
            until(app, lambda: window.last_result is not None, "no real OCR baseline", 85)
            original = window.source.toPlainText()
            assert "pressure relief valves" in original and "1000 scfm" in original, original
            job = window.last_result["id"]
            window._translate_text(False)
            until(app, lambda: bool(window.translation.toPlainText()), "no baseline translation", 40)
            before = window.translation.toPlainText()

            save_from_dialog(window)
            assert Settings(settings.path).value.glossary == RULES
            window.inputs.files([str(image)])
            until(app, lambda: window.last_result["id"] != job, "no second real OCR", 35)
            corrected = window.source.toPlainText()
            assert corrected == original.replace("pressure relief valves", "Pressure Relief Valves"), corrected
            assert window.last_result["original"] == original and "词库校正" in window.state_label.text()
            window._translate_text(False)
            until(app, lambda: bool(window.translation.toPlainText()), "no glossary translation", 40)
            after = window.translation.toPlainText()
            assert after != before and "压力泄放阀" in after and "1000 scfm" in after, (before, after)
            assert "已采用词库译法" in window.translation_status.text()
            history = window.history.load(window.last_result["id"])
            assert history["source"] == corrected and history["translation"] == after
            window.restore_result.click()
            assert window.source.toPlainText() == original
            print("PASS Settings dialog persisted rules; real NASA OCR normalization, original and history checked")
            print(f"PASS real MarianMT with preferred term; before={before!r}; after={after!r}")
        finally:
            window.cleanup()
            window.hide()


if __name__ == "__main__":
    main()
