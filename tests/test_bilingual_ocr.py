"""Real screenshots/inputs through OCR → auto-detect → pinned offline translation."""
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QImage, QPainter
from PySide6.QtWidgets import QApplication

from app.hotkeys import DEFAULTS
from app.settings import Settings
from app.translation.controller import Translation
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


def sample(path, wording, font_name):
    img = QImage(930, 155, QImage.Format.Format_RGB32)
    img.fill(Qt.GlobalColor.white)
    with QPainter(img) as painter:
        font = QFont(font_name)
        font.setPixelSize(50)
        painter.setFont(font)
        painter.drawText(30, 96, wording)
    assert img.save(str(path))


def main():
    root = Path(sys.argv[1]).resolve()
    app = QApplication([])
    with tempfile.TemporaryDirectory(dir="work") as directory, \
            patch.object(Translation, "model_directory_for", lambda self, direction: root / direction):
        tmp = Path(directory)
        settings = Settings(tmp / "settings.json")
        settings.save(auto_copy=False, device="gpu", model_cache=str(root / "ocr"),
                      hotkeys=dict.fromkeys(DEFAULTS, ""))
        assert settings.value.auto_translate and settings.value.translate_source == "auto"
        w = MainWindow(settings, app_icon())
        try:
            for name, wording, font, direction, compare in (
                ("zh", "文件已经准备好了。", "Microsoft YaHei UI", "中文→英语",
                 lambda s: "ready" in s.lower() and ("document" in s.lower() or "file" in s.lower())),
                ("en", "The document is ready.", "Segoe UI", "英语→简体中文",
                 lambda s: ("文件" in s or "文档" in s) and "准备" in s),
            ):
                path = tmp / (name + ".png")
                sample(path, wording, font)
                w.inputs.files([str(path)])
                until(app, lambda: bool(w.translation.toPlainText()) and direction in w.translation_status.text(),
                      "OCR auto translation failed", 95)
                assert w.translate_source.currentData() == "auto"
                source, target = w.source.toPlainText(), w.translation.toPlainText()
                assert wording.rstrip("。.") in source and compare(target), (source, target)
                assert w.history.load(w.last_result["id"])["translation"] == target
                print(f"PASS actual GPU OCR + {direction} without manual language selection: {source} -> {target}")

            w.source.setPlainText("Open")
            until(app, lambda: "打开" in w.translation.toPlainText(), "short Latin label not auto-detected", 20)
            print("PASS short English label auto-detects without confidence rejection")
        finally:
            w.cleanup()


if __name__ == "__main__":
    main()
