"""Run an actual per-user install, local OCR+translation, and uninstall on this host."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import tempfile
import time
import winreg

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QGuiApplication, QImage, QPainter

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / "work" / "stage6"
EXE = ROOT / "outputs" / "LocalOCR-0.7.6-Windows-x64-Setup.exe"
KEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\{0C58BCCF-457C-4DDE-B10F-74CF25B0E566}_is1"


def registry():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            return winreg.QueryValueEx(key, "InstallLocation")[0]
    except FileNotFoundError:
        return None


def history(settings, device):
    path = settings.with_suffix(".history.sqlite3")
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path, timeout=0.5)) as conn:
        try:
            return conn.execute("SELECT engine,device,source,translation FROM result_history "
                                "WHERE device = ? AND translation <> '' ORDER BY created DESC LIMIT 1",
                                (device,)).fetchone()
        except sqlite3.OperationalError as exc:
            if "no such table" not in str(exc):
                raise
            return None


def open_app(installed, settings, device, image, scratch, env, *, glossary=False):
    cmd = [str(installed / "LocalOCR.exe"), "--settings", str(settings), "--show", "--input", str(image)]
    prefs = {"device": device, "auto_ocr": True, "auto_copy": False, "history_enabled": True,
             "auto_translate": True, "translate_source": "en"}
    if glossary:
        prefs["glossary"] = " | The document | 这份工程文件"
    settings.write_text(json.dumps(prefs), encoding="utf-8")
    app = subprocess.Popen(cmd, cwd=scratch, env=env)
    began = time.monotonic()
    try:
        for _ in range(360):
            assert app.poll() is None, f"exited unexpectedly: {app.returncode}"
            row = history(settings, device)
            if row:
                break
            time.sleep(0.5)
        else:
            raise AssertionError(f"No actual {device} OCR+translation result in {settings.with_suffix('.history.sqlite3')}")
        engine, used, source, translation = row
        assert engine == "ocr" and used == device, row
        assert "document is ready" in source.lower() and "works offline" in source.lower(), row
        assert ("文件" in translation or "文档" in translation) and "离线" in translation, row
        if glossary:
            assert "这份工程文件" in translation, row
            print("PASS packaged offline worker applies preferred glossary term", flush=True)
        print(f"PASS installed {device} real OCR + local EN to ZH: {time.monotonic() - began:.2f}s "
              f"{source!r} => {translation!r}", flush=True)
        subprocess.run(cmd[:4], cwd=scratch, env=env, timeout=8, check=True)
        assert app.poll() is None
        print("PASS installed duplicate exits and first instance remains running", flush=True)
    finally:
        if app.poll() is None:
            app.terminate()
            app.wait(15)
            # Forced teardown (to avoid mouse/clipboard changes to the user's
            # desktop) can leave worker DLLs mapped until their pipe reaches EOF.
            powershell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
            wait_workers = (f'Get-CimInstance Win32_Process -Filter "ParentProcessId={app.pid}" | '
                            'ForEach-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue } | '
                            'Wait-Process -Timeout 25 -ErrorAction Stop')
            subprocess.run([str(powershell), "-NoProfile", "-NonInteractive", "-Command", wait_workers],
                           cwd=scratch, env=env, timeout=32, check=True, creationflags=subprocess.CREATE_NO_WINDOW)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--installer", type=Path, default=EXE)
    parser.add_argument("--glossary", action="store_true", help="Also verify the installed glossary worker path")
    parser.add_argument("--wheelhouse", type=Path)
    args = parser.parse_args()
    if registry() is not None:
        raise SystemExit("Existing user installation detected; test made no changes.")
    test = Path(tempfile.mkdtemp(prefix="qa-", dir=ROOT / "work"))
    # Keep the install root short enough for applications with legacy MAX_PATH APIs.
    installed = test / "软件"
    scratch = test / "data"
    scratch.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTHON", "CONDA", "QT_", "PADDLE", "VIRTUAL_ENV"))}
    env.update(PATH=os.pathsep.join([str(Path(os.environ["SystemRoot"]) / "System32"), os.environ["SystemRoot"]]))
    env.update(TMP=str(scratch), TEMP=str(scratch), PYTHONUTF8="1")
    app = QGuiApplication([])
    image = scratch / "实际输入.png"
    sample = QImage(1040, 235, QImage.Format.Format_RGB32)
    sample.fill(Qt.GlobalColor.white)
    painter = QPainter(sample)
    painter.setFont(QFont("Segoe UI", 34))
    painter.drawText(35, 86, "The document is ready.")
    painter.drawText(35, 164, "This machine works offline.")
    painter.end()
    assert sample.save(str(image))
    settings = scratch / "settings-cpu.json"
    opts = ["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"]
    print("Installing into:", installed, flush=True)
    try:
        subprocess.run([str(args.installer.resolve()), *opts, f"/DIR={installed}", "/TASKS=", f"/LOG={test / 'install.log'}"],
                       cwd=scratch, env=env, check=True, timeout=180)
        assert Path(registry()) == installed, registry()
        assert (installed / "LocalOCR.exe").is_file() and (installed / "runtime" / "python" / "python.exe").is_file()
        assert not (installed / "runtime" / "ocr-gpu").exists()
        print("PASS real per-user installation; GPU component and model weights not preinstalled", flush=True)
        cpu_models = installed / "models" / "ocr" / "official_models"
        cpu_models.mkdir(parents=True)
        for leaf in ("PP-OCRv6_medium_det", "PP-OCRv6_medium_rec"):
            shutil.copytree(ROOT / "work" / "model-cache" / "official_models" / leaf, cpu_models / leaf)
        shutil.copytree(ROOT / "work" / "translation-model", installed / "models" / "en-zh")
        open_app(installed, settings, "cpu", image, scratch, env, glossary=args.glossary)
        if args.wheelhouse:
            gpu = [str(installed / "runtime" / "python" / "python.exe"), "-B", "-I", "-S",
                   str(installed / "_internal" / "packaging" / "gpu.py")]
            with (test / "gpu.log").open("wb") as log:
                subprocess.run([*gpu, "--install", "--yes", "--wheelhouse", str(args.wheelhouse.resolve())],
                               cwd=scratch, env=env, check=True, timeout=280, stdout=log, stderr=subprocess.STDOUT)
            assert (installed / "runtime" / "ocr-gpu" / "ready").is_file()
            print("PASS optional GPU installed from hashed wheels; CUDA kernel verified", flush=True)
            try:
                open_app(installed, scratch / "settings-gpu.json", "gpu", image, scratch, env)
            finally:
                subprocess.run([*gpu, "--remove", "--yes"], cwd=scratch, env=env, check=True, timeout=80)
                assert not (installed / "runtime" / "ocr-gpu").exists()
            print("PASS optional GPU removed without touching CPU runtime", flush=True)
    finally:
        uninstall = next(installed.glob("unins*.exe"), None)
        if uninstall:
            subprocess.run([str(uninstall), *opts, f"/LOG={test / 'uninstall.log'}"],
                           cwd=scratch, env=env, check=True, timeout=180)
            for _ in range(40):
                if not (installed / "unins000.exe").exists():
                    break
                time.sleep(0.25)
            assert registry() is None and not (installed / "LocalOCR.exe").exists(), installed
            assert (installed / "models" / "ocr" / "official_models").is_dir()
            print("PASS per-user uninstallation removed program and registration; preserved downloaded models", flush=True)
    assert history(settings, "cpu"), "user history did not survive uninstall"
    print("PASS settings and history retained outside the application folder", flush=True)


if __name__ == "__main__":
    main()
