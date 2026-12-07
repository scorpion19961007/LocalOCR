"""Stage 1: execute one upstream pipeline on a real local image and record evidence."""
import argparse
import ctypes as C
import json
import os
from pathlib import Path
import platform
import statistics
import sys
import threading
import time
from ctypes import wintypes as W
from importlib.metadata import version


class Counters(C.Structure):
    _fields_ = [("cb", W.DWORD), ("faults", W.DWORD)] + [
        (name, C.c_size_t) for name in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage",
        )
    ]


def memory():
    proc = C.WinDLL("kernel32").GetCurrentProcess
    proc.restype = W.HANDLE
    get = C.WinDLL("psapi", use_last_error=True).GetProcessMemoryInfo
    get.argtypes = [W.HANDLE, C.POINTER(Counters), W.DWORD]
    info = Counters()
    info.cb = C.sizeof(info)
    if not get(proc(), C.byref(info), info.cb):
        raise C.WinError(C.get_last_error())
    return {k: round(getattr(info, k) / 2**20, 1) for k in ("WorkingSetSize", "PeakWorkingSetSize")}


class NvMemory(C.Structure):
    _fields_ = [(name, C.c_uint64) for name in ("total", "free", "used")]


def monitor_gpu():
    """NVML sampled device-wide memory (WDDM), not attributed to this process."""
    try:
        nvml = C.WinDLL("nvml.dll")
        handle = C.c_void_p()
        if nvml.nvmlInit_v2() or nvml.nvmlDeviceGetHandleByIndex_v2(0, C.byref(handle)):
            return None, [], None
        def read():
            mem = NvMemory()
            if not nvml.nvmlDeviceGetMemoryInfo(handle, C.byref(mem)):
                return round(mem.used / 2**20, 1)
        values = []
        stop = threading.Event()
        def sample():
            while not stop.is_set():
                value = read()
                if value is not None:
                    values.append(value)
                stop.wait(0.1)
        thread = threading.Thread(target=sample, daemon=True)
        baseline = read()
        thread.start()
        def close():
            stop.set()
            thread.join()
            nvml.nvmlShutdown()
        return baseline, values, close
    except (OSError, AttributeError):
        return None, [], None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pipeline", choices=("ocr", "structure", "vl"))
    parser.add_argument("device", choices=("cpu", "gpu"))
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--no-mkldnn", action="store_true")
    a = parser.parse_args()
    if a.runs < 1 or not a.image.is_file():
        parser.error("a local image and at least one warm run are required")
    a.output.mkdir(parents=True, exist_ok=True)
    a.cache.mkdir(parents=True, exist_ok=True)
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(a.cache.resolve())
    os.environ["PADDLEOCR_HOME"] = str(a.cache.resolve())
    os.environ["PADDLE_PDX_MODEL_SOURCE"] = "BOS"
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    os.environ["HF_HOME"] = str((a.cache / "huggingface").resolve())
    os.environ["XDG_CACHE_HOME"] = str(a.cache.resolve())
    os.environ["MODELSCOPE_CACHE"] = str((a.cache / "modelscope").resolve())
    os.environ["PIP_CACHE_DIR"] = str((a.cache / "pip").resolve())
    os.environ["CUDA_CACHE_PATH"] = str((a.cache / "cuda").resolve())
    if a.offline:
        os.environ["HF_HUB_OFFLINE"] = "1"
        def prohibit_network(event, args):
            if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto"}:
                raise OSError("OCR probe denies Python socket network access")
        sys.addaudithook(prohibit_network)
    base, used, close = monitor_gpu() if a.device == "gpu" else (None, [], None)
    report = dict(pipeline=a.pipeline, device=a.device, sample=a.image.name,
                  python=platform.python_version(), offline_python_guard=a.offline,
                  ram_before=memory(), mkldnn_disabled=a.no_mkldnn,
                  ocr=version("paddleocr"), x=version("paddlex"))
    stage = "import"
    try:
        t = time.perf_counter()
        import paddle
        from paddleocr import PaddleOCR, PPStructureV3, PaddleOCRVL
        report["framework"] = paddle.__version__
        report["import_s"] = round(time.perf_counter() - t, 3)
        stage = "framework_op"
        device = "gpu:0" if a.device == "gpu" else "cpu"
        paddle.set_device(device)
        v = paddle.full([2, 2], 3.0)
        report["tensor_place"] = str(v.place)
        assert float((v @ v).numpy()[0, 0]) == 18.0
        if a.device == "gpu":
            assert "gpu" in str(v.place).lower()
            paddle.device.cuda.synchronize()
        del v
        stage = "load"
        t = time.perf_counter()
        config = dict(device=device, use_doc_orientation_classify=False, use_doc_unwarping=False)
        if a.no_mkldnn:
            config["enable_mkldnn"] = False
        if a.pipeline == "vl":
            pipeline = PaddleOCRVL(**config, pipeline_version="v1.8")
        else:
            config["use_textline_orientation"] = False
            pipeline = (PaddleOCR if a.pipeline == "ocr" else PPStructureV3)(**config)
        report["load_s"] = round(time.perf_counter() - t, 3)
        stage = "infer"
        times = []
        for _ in range(1 + a.runs):
            t = time.perf_counter()
            pages = list(pipeline.predict(str(a.image.resolve())))
            if a.device == "gpu":
                paddle.device.cuda.synchronize()
            times.append(round(time.perf_counter() - t, 3))
        assert pages, "Empty pipeline output"
        report["first_s"], report["warm_s"] = times[0], times[1:]
        report["warm_median_s"] = statistics.median(times[1:])
        if a.device == "gpu":
            report["paddle_dynamic_peak_allocated_mib"] = round(paddle.device.cuda.max_memory_allocated() / 2**20, 1)
        stage = "export"
        for result in pages:
            result.save_to_json(str(a.output))
            if a.pipeline != "ocr":
                result.save_to_markdown(str(a.output))
        assert list(a.output.glob("*_res.json")), "No result JSON"
        report["status"] = "pass"
    except BaseException as e:
        report.update(status="failed", stage=stage, error=f"{type(e).__name__}: {e}")
        raise
    finally:
        if close:
            close()
        report["ram_after"] = memory()
        if base is not None and used:
            report["gpu_wddm_baseline_mib"] = base
            report["gpu_wddm_peak_mib"] = max(used)
            report["gpu_wddm_delta_mib"] = round(max(used) - base, 1)
        (a.output / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(report, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
