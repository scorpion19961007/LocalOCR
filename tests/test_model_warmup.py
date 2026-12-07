"""Cold/warm observations on actual OCR inference and switched local models."""
from pathlib import Path
import sys
import tempfile

from PySide6.QtWidgets import QApplication

from app.hotkeys import DEFAULTS
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


def main():
    cache = Path(sys.argv[1]).resolve()
    app = QApplication([])
    sample = Path("work/samples/general_ocr_002.png").resolve()
    with tempfile.TemporaryDirectory(dir="work") as folder:
        settings = Settings(Path(folder) / "settings.json")
        settings.save(device="gpu", auto_copy=False, model_cache=str(cache), hotkeys=dict.fromkeys(DEFAULTS, ""))
        window = MainWindow(settings, app_icon())
        received = []
        window.ocr.result.connect(received.append)

        def recognize(count):
            window.inputs.files([str(sample)])
            until(app, lambda: len(received) == count or window.ocr.request is None, "no real OCR result", 110)
            assert len(received) == count, window.state_label.text()
            assert "BOARDINGPASS" in "".join(received[-1]["text"].upper().split()), received[-1]["text"][:300]
            return received[-1]

        def switch(engine):
            window.model.setCurrentIndex(window.model.findData(engine))
            until(app, lambda: window.ocr.key is not None and window.ocr.key[0] == engine
                  and window.ocr.request is None and window.ocr.warm_ok, "switch warmup did not finish", 150)
            assert len(received) == 1 and len(window.history.list()) == 1

        try:
            cold = recognize(1)
            switch("structure")
            switch("ocr")
            pid = window.ocr.process.processId()
            warm = recognize(2)
            assert window.ocr.process.processId() == pid
            assert cold["text"] == warm["text"]
            print(f"PASS switched Structure and OCR used real background warmup; no extra result/history; "
                  f"OCR request cold={cold['total_ms']}ms after-warmup={warm['total_ms']}ms; "
                  f"inference cold={cold['infer_ms']}ms after-warmup={warm['infer_ms']}ms", flush=True)
        finally:
            window.cleanup()


if __name__ == "__main__":
    main()
