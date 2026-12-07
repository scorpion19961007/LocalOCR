"""Exercise actual OCR and offline translation using Qt's isolated clipboard."""
import os
from pathlib import Path
import subprocess
import tempfile

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtWidgets import QApplication

from app.capture.inputs import read_image
from app.ocr.catalog import python_for
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]


def main():
    app = QApplication([])
    app.setApplicationName("LocalOCR")
    assert app.platformName() == "offscreen"
    os.environ.pop("QT_QPA_PLATFORM", None)
    clipboard = app.clipboard()
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as temp:
        work = Path(temp)
        settings = Settings(work / "settings.json")
        assert settings.value.auto_copy and settings.value.copy_mode == "source"
        settings.save(device="cpu", history_enabled=False, auto_translate=False)
        window = MainWindow(settings, app_icon())
        image = work / "source.png"
        # Qt's Windows offscreen plugin may not expose system fonts. Rasterize a
        # known text using the existing CPU profile's Pillow and the real font.
        font = Path(os.environ["SystemRoot"]) / "Fonts" / "segoeui.ttf"
        subprocess.run([str(python_for("cpu")), "-I", "-c",
                        "import sys; from PIL import Image, ImageDraw, ImageFont;"
                        "image=Image.new('RGB',(1040,235),'white');"
                        "draw=ImageDraw.Draw(image); font=ImageFont.truetype(sys.argv[1],52);"
                        "draw.text((35,25),'The document is ready.',font=font,fill='black');"
                        "draw.text((35,110),'This machine works offline.',font=font,fill='black');"
                        "image.save(sys.argv[2])", str(font), str(image)], check=True, timeout=12)
        try:
            window.ocr.notice.connect(lambda message: print(message, flush=True))
            clipboard.setText("previous clipboard value")
            window.inputs.files([str(image)])
            until(app, lambda: window.last_result is not None, "real OCR not received", 90)
            source = window.source.toPlainText()
            assert "document is ready" in source.lower() and clipboard.text() == source, source
            print("PASS default success auto-copies actual OCR text to isolated Qt clipboard")

            clipboard.setText("previous clipboard value")
            settings.save(copy_mode="both")
            window._translate_snapshot(source, "测试", force_offline=True)
            until(app, lambda: bool(window.translation.toPlainText()), "real translation not received", 30)
            translation = window.translation.toPlainText()
            assert ("文件" in translation or "文档" in translation) and clipboard.text() == source + "\n\n" + translation
            print("PASS both mode copies actual OCR text and actual offline translation")

            clipboard.setText("previous clipboard value")
            settings.save(copy_mode="translation")
            window._translate_snapshot(source, "测试", force_offline=True)
            until(app, lambda: clipboard.text() == translation, "translation-only copy not received", 30)
            print("PASS translation-only mode copies real translated text without its source")

            clipboard.setText("previous clipboard value")
            settings.save(auto_copy=False)
            previous = window.last_result["id"]
            window.inputs.files([str(image)])
            until(app, lambda: window.last_result["id"] != previous, "second real OCR not received", 30)
            assert clipboard.text() == "previous clipboard value"
            print("PASS disabled mode preserves clipboard on an actual new successful OCR result")

            settings.save(auto_copy=True, copy_mode="source", model_cache=str(work / "missing-models"))
            previous = window.last_result["id"]
            window.inputs.files([str(image)])
            until(app, lambda: window.ocr.request is None, "missing-model request did not complete", 25)
            assert window.last_result["id"] == previous and clipboard.text() == "previous clipboard value"
            print("PASS real missing-weight failure leaves the isolated clipboard unchanged")

            settings.save(model_cache="", copy_mode="both", translate_source="en")
            window.hide()
            window.inputs.accept([("测试图片", read_image(image))], translate=True, silent=True)
            until(app, lambda: bool(window.translation.toPlainText()), "silent OCR + translation not received", 60)
            assert window.last_result["silent"] and not window.isVisible()
            assert clipboard.text() == window.source.toPlainText() + "\n\n" + window.translation.toPlainText()
            print("PASS silent result stays hidden and still copies actual matching OCR and translation")
        finally:
            window.cleanup()


if __name__ == "__main__":
    main()
