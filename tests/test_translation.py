"""Actual translation worker, real loopback HTTP and Windows credential-store tests."""
import os
from pathlib import Path
import subprocess
import tempfile
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.capture.windows import USER
from app.ocr.catalog import venv_runtime
from app.settings import Settings
from app.translation import credentials
from app.translation.config import endpoint
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]
ENGLISH = "The document is ready. This machine works without the Internet."
SELECTED = "This machine works without the Internet."


def choose(combo, key):
    combo.setCurrentIndex(combo.findData(key))
    combo.activated.emit(combo.currentIndex())


def wait_for(app, window, tag):
    until(app, lambda: window.translator.current is None and not window.translate_timer.isActive(),
          f"translation did not complete: {tag}", 15)
    out = window.translation.toPlainText()
    assert out, window.translation_status.text()
    assert tag in window.translation_status.text(), window.translation_status.text()
    return out


def select(window, fragment):
    start = window.source.toPlainText().index(fragment)
    cursor = window.source.textCursor()
    cursor.setPosition(start)
    cursor.setPosition(start + len(fragment), QTextCursor.MoveMode.KeepAnchor)
    window.source.setTextCursor(cursor)


def main():
    app = QApplication(["test_translation"])
    clipboard_seq = USER.GetClipboardSequenceNumber()
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as d:
        path = Path(d) / "settings.json"
        settings = Settings(path)
        settings.save(auto_copy=False, auto_translate=False)
        window = MainWindow(settings, app_icon())
        window.show()
        try:
            window.source.setPlainText(ENGLISH)
            window._translate_text(False)
            full = wait_for(app, window, "全文")
            assert ("文件" in full or "文档" in full) and "网" in full, full
            assert window.copy_translation.isEnabled()
            select(window, SELECTED)
            window._translate_text(True)
            part = wait_for(app, window, "选中")
            assert "网" in part and "文件" not in part and "文档" not in part and full != part
            print("PASS actual offline full and selection with language detection")

            window.source.setPlainText("Bonjour. Ce document est en français et doit être traité correctement.")
            window._translate_text(False)
            until(app, lambda: window.translator.current is None, "unsupported source did not settle", 15)
            assert not window.translation.toPlainText() and "非中英文" in window.translation_status.text()
            print("PASS actual language detector declines unsupported offline source")

            window.source.setPlainText(ENGLISH)
            window._translate_text(False)
            window.source.setPlainText("A new edit must invalidate the previous result.")
            until(app, lambda: window.translator.tasks.available, "old local worker still running", 10)
            assert not window.translation.toPlainText()
            settings.save(auto_translate=True)
            window.source.setPlainText("The document is ready.")
            window.source.setPlainText(ENGLISH)
            assert window.translate_timer.isActive()
            auto = wait_for(app, window, "离线")
            assert ("文件" in auto or "文档" in auto) and "网" in auto
            settings.save(auto_translate=False)
            print("PASS edit invalidation and final debounced offline translation")

            key = "LocalOCR-loopback-" + uuid4().hex
            env = os.environ | {"LOCAL_OCR_TEST_KEY": key, "PYTHONUTF8": "1"}
            exe, venv = venv_runtime(ROOT / "work" / "translate")
            bootstrap = ("import runpy,site,sys; from pathlib import Path; "
                         "sys.path.insert(0,sys.argv[1]); sys.prefix=sys.exec_prefix=sys.argv[2]; "
                         "site.addsitedir(str(Path(sys.argv[2])/'Lib'/'site-packages')); "
                         "runpy.run_module('tests.translation_service',run_name='__main__')")
            server = subprocess.Popen([str(exe), "-I", "-S", "-c", bootstrap, str(ROOT), str(venv)],
                                      cwd=ROOT, env=env, stdout=subprocess.PIPE)
            try:
                ready = server.stdout.readline().strip()
                assert ready.isdigit(), ready
                url = f"http://127.0.0.1:{int(ready)}/v1"
                address = endpoint(url)[0]
                credentials.set_key(address, key)
                try:
                    assert credentials.get(address) == key and not credentials.get(address + "-elsewhere")
                    settings.save(api_url=url, api_model="selected", allow_api=False)
                    choose(window.translate_backend, "api")
                    choose(window.translate_source, "en")
                    select(window, SELECTED)
                    window._translate_text(True)
                    assert "明确启用" in window.translation_status.text()
                    assert window.translator.reply is None
                    settings.save(allow_api=True)
                    window._translate_text(True)
                    received = wait_for(app, window, "联网")
                    assert "网" in received and "文件" not in received
                    assert key not in path.read_text(encoding="utf-8")
                    print("PASS explicit opt-in, genuine localhost API translation of only the selection, Windows Credential Manager")

                    settings.save(api_model="formula")
                    formula = r"$ \int_0^1 \frac{x^2}{\sqrt{1+x^3}}\,dx $"
                    window.source.setPlainText("The document is ready.\n\n" + formula + "\n\n" + SELECTED)
                    window._translate_text(False)
                    mixed = wait_for(app, window, "已保留公式")
                    assert mixed.split("\n\n")[1] == formula
                    print("PASS loopback API receives only prose; exact formula restored")
                    window.source.setPlainText(ENGLISH)
                    select(window, SELECTED)

                    settings.save(api_model="redirect")
                    window._translate_text(True)
                    until(app, lambda: window.translator.current is None, "redirect did not settle", 8)
                    assert "HTTP 302" in window.translation_status.text() and not window.translation.toPlainText()
                    settings.save(api_model="slow")
                    window._translate_text(True)
                    assert window.translator.reply is not None
                    QTest.keyClick(window, Qt.Key.Key_Escape)
                    assert not window.translator.current and window.translator.reply is None
                    QTest.qWait(1600)
                    assert not window.translation.toPlainText() and "已取消" in window.translation_status.text()
                    print("PASS no redirect and actual Escape abort discards delayed network response")
                    assert USER.GetClipboardSequenceNumber() == clipboard_seq
                finally:
                    credentials.remove(address)
            finally:
                if server.poll() is None:
                    server.terminate()
                    server.wait(5)
                server.stdout.close()
        finally:
            window.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
