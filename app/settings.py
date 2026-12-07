"""Small, atomic JSON preferences store; no credentials or document data."""
from dataclasses import asdict, dataclass, field, replace
import json
import os
from pathlib import Path
import tempfile

from PySide6.QtCore import QStandardPaths
from app.glossary import parse
from app.hotkeys import DEFAULTS, LEGACY_DEFAULTS, normalize
from app.translation.config import SOURCES, TARGETS, endpoint

THEMES = {"system": "跟随系统", "light": "日间模式", "dark": "夜间模式"}
ENGINES = {"ocr": "PaddleOCR", "structure": "PP-StructureV3", "vl": "PaddleOCR-VL"}
DEVICES = {"auto": "自动设备", "gpu": "NVIDIA GPU", "cpu": "CPU"}
OCR_IDLE_MINUTES = {2: "2 分钟（更省内存）", 10: "10 分钟（默认）", 30: "30 分钟", 0: "保持到手动释放或退出"}


@dataclass(frozen=True)
class Preferences:
    theme: str = "system"
    model: str = "ocr"
    start_minimized: bool = False
    hotkeys: dict[str, str] = field(default_factory=DEFAULTS.copy)
    device: str = "auto"
    model_cache: str = ""
    auto_ocr: bool = True
    auto_copy: bool = True
    copy_tables: bool = False
    preload: bool = False
    warm_on_switch: bool = True
    ocr_idle_minutes: int = 10
    confirm_region: bool = False
    auto_translate: bool = True
    translate_backend: str = "offline"
    translate_source: str = "auto"
    translate_target: str = "zh-Hans"
    allow_api: bool = False
    api_url: str = ""
    api_model: str = ""
    history_enabled: bool = True
    enhance_scans: bool = False
    copy_mode: str = "source"
    silent_capture: bool = False
    glossary: str = ""

    def valid(self):
        try:
            parse(self.glossary)
        except ValueError:
            return False
        if not isinstance(self.api_url, str):
            return False
        if self.api_url:
            try:
                endpoint(self.api_url)
            except ValueError:
                return False
        return (
            isinstance(self.theme, str) and self.theme in THEMES
            and isinstance(self.model, str) and self.model in ENGINES
            and type(self.start_minimized) is bool
            and isinstance(self.device, str) and self.device in DEVICES
            and type(self.ocr_idle_minutes) is int and self.ocr_idle_minutes in OCR_IDLE_MINUTES
            and isinstance(self.model_cache, str) and len(self.model_cache) <= 512
            and not self.model_cache.startswith(("\\\\", "//"))
            and all(type(v) is bool for v in (self.auto_ocr, self.auto_copy, self.copy_tables, self.preload,
                                             self.confirm_region, self.auto_translate, self.allow_api,
                                             self.history_enabled, self.enhance_scans, self.silent_capture,
                                             self.warm_on_switch))
            and isinstance(self.copy_mode, str) and self.copy_mode in {"source", "translation", "both"}
            and isinstance(self.translate_backend, str) and self.translate_backend in {"offline", "api"}
            and isinstance(self.translate_source, str) and self.translate_source in SOURCES
            and isinstance(self.translate_target, str) and self.translate_target in TARGETS
            and isinstance(self.api_model, str) and len(self.api_model) <= 150
            and (not self.allow_api or bool(self.api_url and self.api_model))
        )


def default_path():
    return Path(QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation
    )) / "settings.json"


class Settings:
    def __init__(self, path):
        self.path = Path(path).resolve()
        self.value = Preferences()
        self.error = None
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (ValueError, OSError) as exc:
            self.error = f"读取设置失败，已保留原文件：{exc}"
            return
        if not isinstance(data, dict):
            self.error = "设置格式无效，已保留原文件。"
            return
        theme = data.get("theme", self.value.theme)
        model = data.get("model", self.value.model)
        minimized = data.get("start_minimized", self.value.start_minimized)
        try:
            stored = data.get("hotkeys", DEFAULTS)
            keys = normalize(DEFAULTS if stored == LEGACY_DEFAULTS else stored)
        except ValueError as exc:
            self.error = f"{exc} 已保留原文件。"
            return
        other = {k: data.get(k, getattr(self.value, k)) for k in
                 ("device", "model_cache", "auto_ocr", "auto_copy", "copy_tables", "preload", "confirm_region",
                  "auto_translate", "translate_backend", "translate_source", "translate_target",
                  "allow_api", "api_url", "api_model", "history_enabled", "enhance_scans", "copy_mode",
                  "silent_capture", "glossary", "warm_on_switch", "ocr_idle_minutes")}
        loaded = Preferences(theme, model, minimized, keys, **other)
        if not loaded.valid():
            self.error = "设置值无效，已保留原文件。"
            return
        self.value = loaded

    def save(self, **changes):
        if self.error:
            raise OSError(self.error)
        updated = replace(self.value, **changes)
        updated = replace(updated, hotkeys=normalize(updated.hotkeys))
        if not updated.valid():
            raise ValueError("Invalid Local OCR preferences")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=".settings-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as output:
                json.dump(asdict(updated), output, ensure_ascii=False, indent=2)
                output.write("\n")
                output.flush()
                os.fsync(output.fileno())
            os.replace(name, self.path)
        finally:
            Path(name).unlink(missing_ok=True)
        self.value = updated
