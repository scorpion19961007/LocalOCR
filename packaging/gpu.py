"""Opt-in, hashed GPU provisioning for an installed LocalOCR folder."""
import argparse
import hashlib
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote, urlsplit

from contextlib import contextmanager


def root_path():
    here = Path(__file__).resolve()
    parent = here.parents[2]
    if not (parent / "LocalOCR.exe").is_file():
        raise OSError("Run this script from the installed Local OCR folder.")
    return parent


def local_lock(source, wheelhouse, dest):
    lines = []
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        name, separator, url, sha = shlex.split(line)
        if separator != "@" or not sha.startswith("--hash=sha256:"):
            raise ValueError("GPU lock syntax invalid.")
        filename = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        wheel = wheelhouse / filename
        if not wheel.is_file():
            raise OSError(f"Missing offline wheel: {filename}")
        lines.append(f"{name} @ {wheel.resolve().as_uri()} {sha}")
    dest.write_text("\n".join(lines) + "\n", encoding="utf-8")


@contextmanager
def install_lock(runtime):
    import msvcrt
    with (runtime / ".gpu-lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise OSError("Another GPU maintenance operation is running.") from None
        yield


def remove_profile(path):
    # Windows may release extension-module/DLL image sections asynchronously
    # just after the UI and worker exit. Retry the app-local removal only.
    for delay in (0.0, 0.5, 1.0, 2.0, 4.0, 8.0, 15.0):
        time.sleep(delay)
        try:
            shutil.rmtree(path)
            return
        except OSError as exc:
            if not path.exists():
                return
            if getattr(exc, "winerror", None) not in {5, 32, 33} or delay == 15.0:
                raise
            if delay == 0.0:
                print("Waiting for Windows to release files in the GPU runtime...", flush=True)


def command(root, action, wheels):
    runtime = root / "runtime"
    destination = runtime / "ocr-gpu"
    python = runtime / "python" / "python.exe"
    lock = root / "_internal" / "requirements" / "ocr-gpu.lock.txt"
    pip = root / "_internal" / "packaging" / "pip-bootstrap.whl"
    with lock.open("rb") as fp:
        signature = hashlib.file_digest(fp, "sha256").hexdigest()
    if not python.is_file() or not pip.is_file() or runtime.is_symlink() or runtime.is_junction():
        raise OSError("Invalid installed runtime.")
    with install_lock(runtime):
        if destination.is_symlink() or destination.is_junction() or (destination.exists() and not destination.is_dir()):
            raise OSError("GPU runtime location is not a normal directory.")
        if action == "remove":
            if destination.exists():
                if not (destination / "ready").is_file():
                    raise OSError("Unrecognized GPU directory; did not remove.")
                remove_profile(destination)
            print("Optional GPU runtime removed.")
            return
        if destination.exists():
            marker = destination / "ready"
            if not marker.is_file():
                raise OSError("Unrecognized GPU directory; did not replace.")
            if marker.read_text(encoding="ascii").strip() == signature:
                print("This GPU component is already provisioned.")
                return

        with tempfile.TemporaryDirectory(prefix=".gpu-stage-", dir=runtime) as temp:
            work = Path(temp)
            stage = work / "profile"
            site = stage / "Lib" / "site-packages"
            site.mkdir(parents=True)
            install = [str(python), "-B", "-I", "-S", "-c",
                       "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pip',run_name='__main__')",
                       str(pip), "--isolated", "install", "--require-hashes", "--only-binary=:all:",
                       "--no-compile", "--no-cache-dir", "--disable-pip-version-check", "--target", str(site)]
            req = lock
            if wheels is not None:
                req = work / "offline.lock"
                local_lock(lock, wheels.resolve(), req)
                install.append("--no-index")
            install.extend(["-r", str(req)])
            env = dict(os.environ, TMP=str(work), TEMP=str(work))
            subprocess.run(install, env=env, check=True)
            # Fail before touching the active directory if DLLs or the local device cannot run.
            verify = ("import site,sys;from pathlib import Path;"
                      "sys.prefix=sys.exec_prefix=sys.argv[1];"
                      "site.addsitedir(str(Path(sys.argv[1])/'Lib'/'site-packages'));"
                      "import paddle;paddle.set_device('gpu:0');"
                      "t=paddle.full([2,2],3.0);assert float((t@t).numpy()[0,0])==18;"
                      "print('GPU CUDA kernel verified:',t.place)")
            subprocess.run([str(python), "-B", "-I", "-S", "-c", verify, str(stage)], check=True, timeout=90)
            (stage / "ready").write_text(signature + "\n", encoding="ascii")
            backup = work / "previous"
            if destination.exists():
                destination.rename(backup)
            try:
                stage.rename(destination)
            except OSError:
                if backup.exists() and not destination.exists():
                    backup.rename(destination)
                raise
    print("Optional GPU runtime ready. Restart Local OCR and choose NVIDIA GPU.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--install", action="store_true")
    action.add_argument("--remove", action="store_true")
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--yes", action="store_true", help="Confirm the requested component change")
    args = parser.parse_args()
    if not args.yes:
        if input("Exit Local OCR. Install/remove the optional app-local GPU component? [y/N] ").strip().lower() != "y":
            return 0
    try:
        command(root_path(), "install" if args.install else "remove", args.wheelhouse)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"GPU maintenance did not finish: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
