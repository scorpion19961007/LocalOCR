"""Exercise keyboard, tray, and sign-in settings without changing the user's startup."""
from pathlib import Path
import tempfile
from unittest.mock import patch
from uuid import uuid4
import winreg

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialogButtonBox, QStyle

from app import startup
from app.hotkeys import DEFAULTS, REGISTER, UNREGISTER, HotkeyEdit, chord
from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_capture import machine_hotkey
from tests.test_desktop import until


def main():
    app = QApplication([])
    registry_path = fr"Software\LocalOCR-QA-{uuid4().hex}"
    expected_command = f'"{Path(tempfile.gettempdir()) / "LocalOCR.exe"}"'
    for key in ("F4", "F8", "F2", "F3", "F5", "F1", "F6", "F7", "F9", "F10", "F11"):
        flags, vk = chord(key)
        if REGISTER(None, 1, flags | 0x4000, vk):
            UNREGISTER(None, 1)
            break
    else:
        raise RuntimeError("No single function key is available for the native test")
    with tempfile.TemporaryDirectory() as folder, \
            patch.object(startup, "RUN_KEY", registry_path), \
            patch.object(startup, "command", return_value=expected_command):
        settings = Settings(Path(folder) / "settings.json")
        settings.save(hotkeys=dict.fromkeys(DEFAULTS, ""))
        icon = app_icon()
        w = MainWindow(settings, icon)
        assert not icon.isNull() and w.tray
        expected = QIcon("resources/LocalOCR.ico")
        if expected.isNull():
            expected = app.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView)
        assert w.tray.icon().pixmap(32, 32).toImage() == expected.pixmap(32, 32).toImage()
        with patch("app.ui.window.BUNDLE", Path(folder)):
            builtin = app.style().standardIcon(QStyle.StandardPixmap.SP_FileDialogContentsView)
            assert app_icon().pixmap(32, 32).toImage() == builtin.pixmap(32, 32).toImage()
            assert not builtin.isNull()
        print("PASS native tray icon matches bundled ICO or Qt fallback; missing ICO fallback verified", flush=True)
        failure = []

        def edit(value, *, record_key=False, accept=True, initial=False):
            def perform():
                dialog = QApplication.activeModalWidget()
                try:
                    checkbox = next(c for c in dialog.findChildren(QCheckBox) if c.text().startswith("开机自启"))
                    assert checkbox.isEnabled() and checkbox.isChecked() == initial
                    checkbox.setChecked(value)
                    if record_key:
                        field = next(f for f in dialog.findChildren(HotkeyEdit)
                                     if f.accessibleName() == "区域截图快捷键")
                        field.setFocus()
                        QTest.keyClick(field, getattr(Qt.Key, f"Key_{key}"))
                        assert field.text() == key, field.text()
                    button = QDialogButtonBox.StandardButton.Save if accept else QDialogButtonBox.StandardButton.Cancel
                    dialog.findChild(QDialogButtonBox).button(button).click()
                except Exception as exc:
                    failure.append(exc)
                    dialog.reject()
            QTimer.singleShot(0, perform)
            w.open_settings()
            assert not failure, failure

        try:
            edit(True, record_key=True)
            assert startup.registered() == (expected_command, winreg.REG_SZ)
            assert Settings(settings.path).value.hotkeys["region"] == key
            calls = []
            w.hotkeys.dispatch = calls.append
            machine_hotkey(chord(key))
            until(app, lambda: calls == ["region"], "native F4 did not reach action", 6)
            print(f"PASS settings record and persist {key}; real WM_HOTKEY dispatch", flush=True)

            edit(False, accept=False, initial=True)
            assert startup.enabled()
            edit(False, initial=True)
            assert startup.registered() is None
            try:
                with startup.change(True):
                    raise ValueError("test rollback")
            except ValueError:
                assert startup.registered() is None
            print("PASS settings toggle real test registry on/off; cancel and rollback preserve previous state", flush=True)
        finally:
            w.cleanup()
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, registry_path)
            except FileNotFoundError:
                pass


if __name__ == "__main__":
    main()
