"""Resolve development and frozen paths without requiring a host Python."""
import ctypes
import os
from pathlib import Path
import sys

FROZEN = getattr(sys, "frozen", False)
BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
INSTALL = Path(sys.executable).resolve().parent if FROZEN else BUNDLE


def plain_python():
    binary = INSTALL / "runtime" / "python" / "python.exe" if FROZEN else Path(sys._base_executable)
    if not binary.is_file():
        raise OSError("未找到本地工作进程运行时。")
    return binary


def user_models(settings_file, leaf, development):
    if FROZEN:
        return INSTALL / "models" / leaf
    return BUNDLE / "work" / development


def start_process(process):
    if not FROZEN or os.name != "nt":
        process.start()
        return
    # Installed worker scripts and runtime packages are immutable; don't leave
    # Python cache files behind that the uninstaller didn't create.
    process.setArguments(["-B", *process.arguments()])
    # The PyInstaller bootloader injects this directory into Windows DLL search.
    # Children are the standalone interpreter and must resolve their own DLLs.
    setter = ctypes.windll.kernel32.SetDllDirectoryW
    setter.argtypes = [ctypes.c_wchar_p]
    setter(None)
    try:
        process.start()
    finally:
        setter(str(BUNDLE))
