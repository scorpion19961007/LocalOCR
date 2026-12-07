"""Desktop entry point. This phase does not load models in the GUI."""
import argparse
import ctypes
from pathlib import Path
import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from app.settings import Settings, default_path
from app.system import Instance
from app.ui.window import MainWindow, app_icon


def main():
    parser = argparse.ArgumentParser(description="Local OCR")
    parser.add_argument("--settings", type=Path, help="Use an isolated settings file")
    parser.add_argument("--show", action="store_true", help="Show window even if startup is minimized")
    parser.add_argument("--input", action="append", default=[], metavar="IMAGE", help="Open a local image on first launch")
    args = parser.parse_args()
    if sys.platform == "win32":
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("LocalOCR.Desktop")
    app = QApplication([sys.argv[0]])
    app.setApplicationName("LocalOCR")
    app.setApplicationDisplayName("Local OCR")
    app.setQuitOnLastWindowClosed(False)
    icon = app_icon()
    app.setWindowIcon(icon)
    settings = Settings(args.settings or default_path())
    try:
        settings.path.parent.mkdir(parents=True, exist_ok=True)
        instance = Instance(settings.path, app)
        if not instance.start():
            return 0
    except OSError as exc:
        QMessageBox.critical(None, "Local OCR", str(exc))
        return 1
    window = MainWindow(settings, icon)
    instance.activate.connect(window.show_workspace)
    app.aboutToQuit.connect(window.tasks.shutdown)
    app.aboutToQuit.connect(instance.close)
    if args.show or not settings.value.start_minimized or window.tray is None:
        window.show()
    if args.input:
        QTimer.singleShot(0, lambda: window.inputs.files(args.input))
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
