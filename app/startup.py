"""Opt-in Windows sign-in launch for the installed application."""
from contextlib import contextmanager
from pathlib import Path
import sys
import winreg

from app.paths import FROZEN

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "LocalOCR"


def command():
    return f'"{Path(sys.executable).resolve()}"' if FROZEN else None


def registered():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, VALUE_NAME)
    except FileNotFoundError:
        return None


def enabled():
    expected = command()
    record = registered() if expected else None
    return bool(record and record[1] == winreg.REG_SZ and record[0].casefold() == expected.casefold())


def _write(entry):
    if entry is not None:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            value, kind = entry
            winreg.SetValueEx(key, VALUE_NAME, 0, kind, value)
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass


@contextmanager
def change(requested):
    """Roll the entry back if the accompanying preference save fails."""
    if requested is None:
        yield
        return
    launch = command()
    if not launch or len(launch) > 260:
        raise ValueError("当前程序路径无法用于开机自启。")
    previous = registered()
    target = (launch, winreg.REG_SZ) if requested else None
    if target == previous:
        yield
        return
    _write(target)
    try:
        yield
    except Exception:
        _write(previous)
        raise
