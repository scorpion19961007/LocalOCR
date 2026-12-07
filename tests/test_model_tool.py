"""Validate the actual model-management path without replacing the user's weights."""
from pathlib import Path
import subprocess
import sys
import tempfile

from PySide6.QtWidgets import QApplication

from app.ocr.catalog import ROOT, specs, verify_model
from app.ocr.model_tool import install, locked_base
from app.settings import Settings
from app.ui.models import Models
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until


def main():
    app = QApplication(["test-model-tool"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as folder:
        temp = Path(folder)
        data = temp / "weights"
        data.mkdir()
        name = "PP-LCNet_x1_0_table_cls"
        size = sum(meta["bytes"] for meta in specs()[name]["files"].values())
        assert size < 8 * 2**20, "This smoke test must not download large weights"
        spec = specs()[name]
        base, lock = locked_base(data, temp)
        statuses = []
        with lock:
            install(base, name, spec, temp, lambda *msg: statuses.append(msg))
            assert any(m[0] == "progress" and len(m) == 3 and m[2] == 100 for m in statuses)
            assert verify_model(base / name, spec, deep=True)
            # Hash corruption at identical length must be rejected even if a size scan says ready.
            small = min(spec["files"], key=lambda k: spec["files"][k]["bytes"])
            original = (base / name / small).read_bytes()
            assert original
            (base / name / small).write_bytes(bytes([original[0] ^ 1]) + original[1:])
            assert verify_model(base / name, spec) and not verify_model(base / name, spec, deep=True)
            install(base, name, spec, temp, lambda *msg: statuses.append(msg))
            assert verify_model(base / name, spec, deep=True)
        print("PASS real 6.53 MiB official model download, digest check and corrupt-cache repair", flush=True)

        marker = base / "unrelated.txt"
        marker.write_text("keep", encoding="utf-8")
        script = ROOT / "app" / "ocr" / "model_tool.py"
        result = subprocess.run([sys._base_executable, "-I", "-S", str(script),
                                 "delete", "structure", str(data), str(temp)],
                                capture_output=True, check=True, timeout=60)
        assert b'"status": "ok"' in result.stdout and not (base / name).exists() and marker.is_file()
        print("PASS scoped delete retains neighboring files", flush=True)

        settings = Settings(temp / "settings.json")
        win = MainWindow(settings, app_icon())
        win.show()
        try:
            view = Models(win)
            view.change_path(str(data))
            assert Settings(settings.path).value.model_cache == str(data)
            view.change_path("")
            assert Settings(settings.path).value.model_cache == ""
            view.run("verify")
            until(app, lambda: view.proc is None, "model dialogue did not finish verification", 40)
            assert "SHA-256 校验通过" in view.status.text(), view.status.text()
            print("PASS actual model dialog custom directory and checksum verification", flush=True)
        finally:
            win.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
