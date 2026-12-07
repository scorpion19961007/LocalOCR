"""Pinned local weight inventory, shared by the desktop and isolated worker."""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / "requirements" / "ocr-models.manifest.json"
DEFAULT_CACHE = ROOT / "work" / "model-cache"

GROUPS = {
    "ocr": ("PP-OCRv6_medium_det", "PP-OCRv6_medium_rec"),
    "structure": (
        "PP-DocBlockLayout", "PP-DocLayout_plus-L", "PP-OCRv5_server_det", "PP-OCRv5_server_rec",
        "PP-LCNet_x1_0_table_cls", "SLANeXt_wired", "SLANet_plus", "RT-DETR-L_wired_table_cell_det",
        "RT-DETR-L_wireless_table_cell_det", "PP-FormulaNet_plus-L", "PP-LCNet_x1_0_doc_ori",
        "PP-LCNet_x1_0_textline_ori",
    ),
    "vl": ("PP-DocLayoutV4", "PaddleOCR-VL-1.8"),
}
RELEASES = {"ocr": "PP-OCRv6 medium", "structure": "PP-StructureV3 / PaddleOCR 3.8.0",
            "vl": "PaddleOCR-VL-1.8 (0.9B)"}


def specs():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["models"]


def verify_model(path, spec, *, deep=False):
    if path.is_symlink() or path.is_junction() or not path.is_dir():
        return False
    for relative, info in spec["files"].items():
        item = path / relative
        try:
            if not item.is_file() or item.is_symlink() or item.stat().st_size != info["bytes"]:
                return False
            if deep:
                with item.open("rb") as file:
                    if hashlib.file_digest(file, "sha256").hexdigest() != info["sha256"]:
                        return False
        except OSError:
            return False
    return True


def inventory(cache, engine, *, deep=False):
    catalog = specs()
    base = Path(cache) / "official_models"
    return [(model, verify_model(base / model, catalog[model], deep=deep),
             sum(f["bytes"] for f in catalog[model]["files"].values())) for model in GROUPS[engine]]


def python_for(device):
    return ROOT / "work" / ("ocr-gpu" if device == "gpu" else "ocr-cpu") / "Scripts" / "python.exe"


def runtime_for(device):
    # Windows' venv launcher can create a second interpreter process. Use its real
    # interpreter directly with isolated site paths so QProcess.kill owns the worker.
    return venv_runtime(python_for(device).parent.parent)


def venv_runtime(venv):
    import sys
    if getattr(sys, "frozen", False):
        # Only the three shipped/optional runtime profiles can be selected.
        if venv.name not in {"ocr-cpu", "ocr-gpu", "translate"}:
            return None
        runtime = Path(sys.executable).resolve().parent / "runtime"
        packaged = runtime / venv.name
        executable = runtime / "python" / "python.exe"
        if venv.name == "ocr-gpu" and not (packaged / "ready").is_file():
            return None
        return (executable, packaged) if executable.is_file() and (packaged / "Lib" / "site-packages").is_dir() else None
    try:
        config = dict(line.split(" = ", 1) for line in (venv / "pyvenv.cfg").read_text(
            encoding="utf-8").splitlines() if " = " in line)
        executable = Path(config["executable"])
    except (OSError, ValueError, KeyError):
        return None
    return (executable, venv) if executable.is_file() and (venv / "Lib" / "site-packages").is_dir() else None


def resolved_cache(value, settings=None):
    if value:
        return Path(value).expanduser().resolve()
    if settings is not None:
        from app.paths import user_models
        return user_models(settings, "ocr", "model-cache")
    return DEFAULT_CACHE


def offline(cache):
    import sys

    os.environ.update(
        PADDLE_PDX_CACHE_HOME=str(cache),
        PADDLE_PDX_MODEL_SOURCE="BOS",
        PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK="True",
        HF_HUB_OFFLINE="1",
        HF_HOME=str(cache / "huggingface"),
        MODELSCOPE_CACHE=str(cache / "modelscope"),
        XDG_CACHE_HOME=str(cache),
        CUDA_CACHE_PATH=str(cache / "cuda"),
    )

    def deny(event, _args):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.gethostbyname",
                     "socket.gethostbyname_ex", "socket.sendto"}:
            raise OSError("Local OCR worker does not use network access")

    sys.addaudithook(deny)
