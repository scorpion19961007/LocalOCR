"""Thread-queue Win32 hotkeys. No keyboard hooks."""
import ctypes as C
from ctypes import wintypes as W
from itertools import count

from PySide6.QtCore import QAbstractNativeEventFilter, QEvent, Qt
from PySide6.QtWidgets import QLineEdit

DEFAULTS = {"region": "Ctrl+Alt+Shift+F7", "screen": "Ctrl+Alt+Shift+F10", "clipboard": "Ctrl+Alt+Shift+F11",
            "show": "Ctrl+Alt+Shift+F6", "translate": "Ctrl+Alt+Shift+F9"}
LEGACY_DEFAULTS = {"region": "Ctrl+Alt+A", "screen": "Ctrl+Alt+S", "clipboard": "Ctrl+Alt+V",
                   "show": "Ctrl+Alt+O", "translate": "Ctrl+Alt+T"}
LABELS = {"region": "区域截图", "screen": "全屏截图", "clipboard": "剪贴板图片", "show": "呼出主界面",
          "translate": "截图并离线翻译"}
MODS = {"CTRL": 2, "ALT": 1, "SHIFT": 4}
FUNCTION_KEYS = {f"F{n}": 111 + n for n in range(1, 12)}
KEYS = {chr(k): k for k in range(48, 58)} | {chr(k): k for k in range(65, 91)} | FUNCTION_KEYS | {
    "BACKSPACE": 0x08, "TAB": 0x09, "ENTER": 0x0D, "SPACE": 0x20, "PAGEUP": 0x21, "PAGEDOWN": 0x22,
    "END": 0x23, "HOME": 0x24, "LEFT": 0x25, "UP": 0x26, "RIGHT": 0x27, "DOWN": 0x28,
    "PRINTSCREEN": 0x2C, "INSERT": 0x2D, "DELETE": 0x2E,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF,
    "`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
KEY_NAMES = {v: k if len(k) == 1 or k.startswith("F") else k.title() for k, v in KEYS.items()}
USER = C.WinDLL("user32", use_last_error=True)
REGISTER = USER.RegisterHotKey
REGISTER.argtypes = [W.HWND, C.c_int, W.UINT, W.UINT]
UNREGISTER = USER.UnregisterHotKey
UNREGISTER.argtypes = [W.HWND, C.c_int]


def chord(text):
    if not isinstance(text, str) or len(text) > 40:
        raise ValueError("快捷键格式无效。")
    if not text.strip():
        return None
    text = text.strip()
    if text.endswith("++"):
        text = text[:-1] + "="
    parts = [p.upper().strip() for p in text.split("+")]
    mods, key = parts[:-1], parts[-1]
    if len(set(mods)) != len(mods) or any(m not in MODS for m in mods) or key not in KEYS or (
            not mods and key not in FUNCTION_KEYS):
        raise ValueError("F1–F11 可单独使用；其他按键请搭配 Ctrl、Alt 或 Shift。")
    return sum(MODS[m] for m in mods), KEYS[key]


def shortcut_text(flags, key):
    return "+".join([name.title() for name, mask in MODS.items() if flags & mask] + [KEY_NAMES[key]])


class HotkeyEdit(QLineEdit):
    def __init__(self, value):
        super().__init__(value)
        self.setReadOnly(True)
        self.setPlaceholderText("点击后按 F1–F11 或组合键")
        self.setToolTip("可单按 F1–F11；单按 Backspace 或 Delete 清除。")

    def event(self, event):
        if event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            mods = event.modifiers()
            allowed = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier
            flags = sum(mask for mod, mask in ((Qt.KeyboardModifier.ControlModifier, 2),
                        (Qt.KeyboardModifier.AltModifier, 1), (Qt.KeyboardModifier.ShiftModifier, 4)) if mods & mod)
            if mods == (mods & allowed):
                key = event.nativeVirtualKey()
                if key not in KEY_NAMES:
                    try:
                        name = (Qt.Key(event.key()).name or "").removeprefix("Key_").upper()
                    except ValueError:
                        name = ""
                    symbol = {"RETURN": "ENTER", "BACKTAB": "TAB", "PLUS": "=", "EQUAL": "=", "MINUS": "-",
                              "COMMA": ",", "PERIOD": ".", "SLASH": "/", "BACKSLASH": "\\",
                              "SEMICOLON": ";", "BRACKETLEFT": "[", "BRACKETRIGHT": "]",
                              "QUOTELEFT": "`", "APOSTROPHE": "'", "PRINT": "PRINTSCREEN"}.get(name, name)
                    key = KEYS.get(symbol)
                if key in KEY_NAMES and (flags or key in FUNCTION_KEYS.values()):
                    if event.type() == QEvent.Type.KeyPress:
                        self.setText(shortcut_text(flags, key))
                    event.accept()
                    return True
            if not mods and event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                if event.type() == QEvent.Type.KeyPress:
                    self.clear()
                event.accept()
                return True
        return super().event(event)


def normalize(values):
    if isinstance(values, dict) and set(values) == set(DEFAULTS) - {"translate"}:
        values = values | {"translate": DEFAULTS["translate"]}
    if not isinstance(values, dict) or set(values) != set(DEFAULTS):
        raise ValueError("快捷键配置不完整。")
    seen, result = set(), {}
    for action, text in values.items():
        value = chord(text)
        if value in seen:
            raise ValueError(f"{LABELS[action]}：与本软件另一项快捷键重复。")
        if value is None:
            result[action] = ""
        else:
            seen.add(value)
            flags, key = value
            result[action] = shortcut_text(flags, key)
    return result


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, app, dispatch):
        super().__init__()
        self.app = app
        self.dispatch = dispatch
        self.ids = count(1)
        self.bindings = {}
        self.suspended = None
        self.profile = dict.fromkeys(DEFAULTS, "")
        app.installNativeEventFilter(self)

    def _try_register(self, value, label):
        key_id = next(self.ids)
        if key_id > 0xBFFF:
            raise OSError("快捷键注册次数过多，请重启软件。")
        if not REGISTER(None, key_id, value[0] | 0x4000, value[1]):
            raise OSError(f"{label}：快捷键已被占用或被系统保留（Win32 {C.get_last_error()}）。")
        return key_id

    def startup(self, values):
        errors = []
        for action, text in values.items():
            if text:
                value = chord(text)
                try:
                    self.bindings[value] = (self._try_register(value, f"{LABELS[action]} {text}"), action)
                except OSError as exc:
                    errors.append(str(exc))
        self.profile = values.copy()
        return errors

    def replace(self, values, commit):
        """Register new chords and save settings before releasing old chords."""
        desired = normalize(values)
        staged = {}
        try:
            for action, text in desired.items():
                value = chord(text)
                if value is None:
                    continue
                if value in self.bindings:
                    staged[value] = (self.bindings[value][0], action)
                elif text != self.profile[action] or value in (self.suspended or ()):
                    staged[value] = (self._try_register(value, f"{LABELS[action]} {text}"), action)
            commit(desired)
        except Exception:
            for value, (key_id, _) in staged.items():
                if value not in self.bindings:
                    UNREGISTER(None, key_id)
            raise
        for value, (key_id, _) in self.bindings.items():
            if value not in staged:
                UNREGISTER(None, key_id)
        self.bindings = staged
        self.suspended = None
        self.profile = desired

    def suspend(self):
        self.suspended = set(self.bindings)
        for key_id, _ in self.bindings.values():
            UNREGISTER(None, key_id)
        self.bindings.clear()

    def resume(self):
        if self.suspended is None:
            return []
        self.suspended = None
        return self.startup(self.profile)

    def inactive(self):
        return [f"{LABELS[action]} {text}" for action, text in self.profile.items()
                if text and chord(text) not in self.bindings]

    def nativeEventFilter(self, event_type, ptr):
        if bytes(event_type) in (b"windows_dispatcher_MSG", b"windows_generic_MSG"):
            message = W.MSG.from_address(int(ptr))
            if message.message == 0x0312:
                for key_id, action in self.bindings.values():
                    if message.wParam == key_id:
                        # Defer widget creation and modal input handling out of the native callback.
                        from PySide6.QtCore import QTimer
                        QTimer.singleShot(0, lambda selected=action: self.dispatch(selected))
                        return True, 0
        return False, 0

    def close(self):
        for key_id, _ in self.bindings.values():
            UNREGISTER(None, key_id)
        self.bindings.clear()
        self.app.removeNativeEventFilter(self)
