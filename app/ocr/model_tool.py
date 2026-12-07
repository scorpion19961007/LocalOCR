"""Explicit management operations for the pinned local model snapshot."""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tarfile
import tempfile
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import GROUPS, specs, verify_model

HOST = "paddle-model-ecology.bj.bcebos.com"


def output(status, text, percent=None):
    print(json.dumps({"status": status, "text": text, "percent": percent}, ensure_ascii=True), flush=True)


def trusted_url(url):
    p = urlsplit(url)
    return p.scheme == "https" and p.hostname == HOST and not p.username and not p.password


class OfficialOrigin(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not trusted_url(newurl):
            raise OSError("模型下载跳转到了非官方来源。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def read_archive(archive, out, spec):
    """Never extract archive paths. Copy only expected regular files to fixed destinations."""
    seen = set()
    expected = spec["files"]
    with tarfile.open(archive, mode="r:*") as tar:
        for member in tar:
            parts = PurePosixPath(member.name.replace("\\", "/")).parts
            if parts and (parts[0] == "/" or ".." in parts or ":" in parts[0]):
                raise ValueError("模型归档路径无效。")
            matching = next((path for path in ("/".join(parts), "/".join(parts[1:])) if path in expected), None)
            if matching is None:
                continue
            if not member.isfile() or matching in seen or member.size != expected[matching]["bytes"]:
                raise ValueError("模型归档文件不符合清单。")
            dest = out / matching
            dest.parent.mkdir(parents=True, exist_ok=True)
            digest = hashlib.sha256()
            with tar.extractfile(member) as source, dest.open("xb") as sink:
                while block := source.read(2**20):
                    sink.write(block)
                    digest.update(block)
            if digest.hexdigest() != expected[matching]["sha256"]:
                raise ValueError(f"模型校验失败：{matching}")
            seen.add(matching)
    if seen != set(expected):
        raise ValueError("模型归档不完整。")


def destination(base, name, spec):
    path = base / name
    if path.is_symlink() or path.is_junction() or (path.exists() and not path.is_dir()):
        raise OSError(f"{name}：目标目录类型不受支持。")
    if path.is_dir():
        known = {Path(k).parts[0] for k in spec["files"]}
        if any(item.name not in known or item.is_symlink() or item.is_junction() for item in path.iterdir()):
            raise OSError(f"{name}：目录含额外文件或链接，请先整理或另选缓存位置。")
    return path


def install(base, name, spec, scratch, report=output):
    dest = destination(base, name, spec)
    if verify_model(dest, spec, deep=True):
        return
    size = sum(f["bytes"] for f in spec["files"].values())
    url = spec["source"]
    if not trusted_url(url):
        raise ValueError("模型来源不在官方允许列表。")
    if shutil.disk_usage(scratch).free < size * 2 + 16 * 2**20:
        raise OSError(f"{name}：磁盘不足。")
    with tempfile.TemporaryDirectory(prefix="weight-", dir=scratch) as temp:
        tmp = Path(temp)
        archive = tmp / "artifact.tar"
        report("progress", f"正在下载 {name}", 0)
        with build_opener(OfficialOrigin()).open(url, timeout=40) as response, archive.open("xb") as file:
            if not trusted_url(response.geturl()):
                raise OSError("模型下载跳转到了非官方来源。")
            length = (response.headers.get("Content-Length") or "").strip()
            target = int(length) if length.isdigit() else size
            read = 0
            last = -1
            while block := response.read(2**20):
                read += len(block)
                if read > size + 48 * 2**20:
                    raise OSError("归档大小超出清单范围。")
                file.write(block)
                percent = min(99, read * 100 // max(1, target))
                if percent != last:
                    last = percent
                    report("progress", f"正在下载 {name}", percent)
        staged = tmp / "new"
        staged.mkdir()
        report("progress", f"正在验证 {name}")
        read_archive(archive, staged, spec)
        backup = tmp / "previous"
        if dest.exists():
            dest.rename(backup)
        try:
            staged.rename(dest)
        except OSError:
            if backup.exists() and not dest.exists():
                backup.rename(dest)
            raise
        report("progress", f"{name} 已安装", 100)


def locked_base(cache, work):
    import msvcrt

    if cache.is_symlink() or cache.is_junction() or work.is_symlink() or work.is_junction():
        raise OSError("模型缓存路径不受支持。")
    cache.mkdir(parents=True, exist_ok=True)
    base = cache / "official_models"
    if base.is_symlink() or base.is_junction():
        raise OSError("模型目录不能是链接或挂载点。")
    base.mkdir(exist_ok=True)
    lock_path = cache / ".localocr-install.lock"
    if lock_path.is_symlink() or lock_path.is_junction():
        raise OSError("模型锁路径不能是链接。")
    lock = lock_path.open("a+b")
    try:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        lock.close()
        raise OSError("该模型缓存有另一个管理操作正在运行。") from None
    return base, lock


def main():
    action, group, path, temp = sys.argv[1:]
    models = specs()
    cache, work = Path(path), Path(temp)
    if action not in {"verify", "install", "delete"} or group not in GROUPS:
        return 2
    try:
        base, lock = locked_base(cache, work)
        with lock:
            broken = []
            for name in GROUPS[group]:
                spec = models[name]
                dest = base / name
                if action == "install":
                    install(base, name, spec, work)
                elif action == "delete":
                    dest = destination(base, name, spec)
                    if dest.is_dir():
                        shutil.rmtree(dest)
                else:
                    output("progress", f"校验 {name}")
                    if not verify_model(dest, spec, deep=True):
                        broken.append(name)
            if broken:
                output("error", "缺少或校验失败：" + "、".join(broken))
                return 3
        output("ok", {"verify": "所选模型 SHA-256 校验通过。", "install": "所选固定版本已安装并校验。",
                      "delete": "已删除所选管线的模型文件。"}[action], 100)
        return 0
    except (OSError, ValueError, tarfile.TarError) as exc:
        output("error", str(exc)[:400])
        return 4


if __name__ == "__main__":
    raise SystemExit(main())
