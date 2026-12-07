"""Pinned offline MarianMT asset staging. Inference never downloads by itself."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[2]
MODEL = ROOT / "work" / "translation-model"
MODEL_ZH = ROOT / "work" / "translation-model-zh-en"


def spec(direction="en-zh"):
    name = {"en-zh": "translation-model.json", "zh-en": "translation-model-zh-en.json"}[direction]
    return json.loads((ROOT / "requirements" / name).read_text(encoding="utf-8"))


def check(path, direction="en-zh"):
    expected = spec(direction)["files"]
    for name, (size, sha) in expected.items():
        source = path / name
        if not source.is_file() or source.stat().st_size != size:
            raise ValueError(f"翻译模型文件缺失或大小不符：{name}")
        with source.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != sha:
                raise ValueError(f"翻译模型校验失败：{name}")


def prepare(supplied=None, destination=MODEL, direction="en-zh"):
    if destination.exists():
        check(destination, direction)
        return
    destination.parent.mkdir(parents=True, exist_ok=True)
    model = spec(direction)
    with tempfile.TemporaryDirectory(prefix="marian-", dir=destination.parent) as work:
        stage = Path(work) / "ready"
        stage.mkdir()
        for name, (size, _) in model["files"].items():
            dest = stage / name
            if supplied:
                shutil.copyfile(supplied / name, dest)
            else:
                remote = f"{model['subdir']}/{name}" if model.get("subdir") else name
                url = f"https://huggingface.co/{model['conversion']}/resolve/{model['revision']}/{remote}?download=true"
                with urlopen(url, timeout=45) as response, dest.open("xb") as target:
                    left = size
                    while data := response.read(min(2**20, left + 1)):
                        left -= len(data)
                        if left < 0:
                            raise ValueError(f"翻译模型文件超出清单大小：{name}")
                        target.write(data)
        check(stage, direction)
        stage.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    choice = parser.add_mutually_exclusive_group(required=True)
    choice.add_argument("--from-dir", type=Path)
    choice.add_argument("--download", action="store_true", help="Download about 79 MiB of pinned model files")
    parser.add_argument("--direction", choices=("en-zh", "zh-en"), default="en-zh")
    parser.add_argument("--destination", type=Path)
    args = parser.parse_args()
    prepare(args.from_dir, args.destination or (MODEL_ZH if args.direction == "zh-en" else MODEL), args.direction)
    print("MarianMT local model SHA-256 verified.")
