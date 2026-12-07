"""One offline Paddle instance. stdin: JSON header + bounded raw BGR; stdout: JSON lines."""
import json
import os
from pathlib import Path
import site
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import GROUPS, inventory, offline

LIMIT = 32_000_000


def serial(result):
    raw = result.json
    return raw.get("res", raw)


def normalize(engine, results):
    if engine == "ocr":
        lines = []
        confidence = []
        for result in results:
            result = serial(result)
            texts = result.get("rec_texts", [])
            scores = result.get("rec_scores", [])
            lines.extend(str(x) for x in texts if str(x).strip())
            for text, score in zip(texts, scores):
                if str(text).strip() and 0 <= float(score) <= 1:
                    confidence.append([str(text), float(score)])
        return {"text": "\n".join(lines), "tables": [], "rich": [], "lines": confidence, "blocks": len(lines)}
    from html.parser import HTMLParser

    class TableText(HTMLParser):
        def __init__(self, html):
            super().__init__()
            self.parts = []
            self.feed(html)
            self.close()

        def handle_data(self, data):
            self.parts.append(data)

        def handle_endtag(self, tag):
            if tag in {"td", "th", "tr"}:
                self.parts.append("\n" if tag == "tr" else "\t")

    lines, tables, rich, count = [], [], [], 0
    for result in results:
        for block in serial(result).get("parsing_res_list", []):
            label = block.get("block_label", "")
            content = str(block.get("block_content", "") or "").strip()
            if not content or label in {"image", "chart"}:
                continue
            count += 1
            if label == "table":
                tables.append(content[:260_000])
                rich.append({"table": tables[-1]})
                plain = "".join(TableText(content).parts).strip()
                if plain:
                    lines.append(plain)
            else:
                lines.append(content)
                rich.append({"text": content, "formula": True}
                            if label in {"formula", "display_formula", "inline_formula"} else {"text": content})
    return {"text": "\n\n".join(lines), "tables": tables, "rich": rich, "blocks": count}


def main():
    engine, device, directory, environment = sys.argv[1:]
    if engine not in GROUPS or device not in {"cpu", "gpu"}:
        return 2
    # Fence third-party stdout: the GUI parses only our JSON protocol, not library logs.
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())

    def send(kind, **fields):
        channel.write((json.dumps({"type": kind, **fields}, ensure_ascii=True) + "\n").encode("ascii"))
        channel.flush()

    cache = Path(directory).resolve()
    offline(cache)
    sys.prefix = sys.exec_prefix = environment
    site.addsitedir(str(Path(environment) / "Lib" / "site-packages"))
    try:
        bad = [m for m, ok, _ in inventory(cache, engine, deep=True) if not ok]
        if bad:
            send("error", code="weights", message="缺少或损坏的模型文件：" + "、".join(bad))
            return 3
    except (OSError, ValueError, KeyError):
        send("error", code="weights", message="读取本地模型清单失败。")
        return 3

    try:
        begin = time.perf_counter()
        import numpy as np
        import paddle
        from paddleocr import PaddleOCR, PaddleOCRVL, PPStructureV3
        if device == "gpu" and (not paddle.is_compiled_with_cuda() or paddle.device.cuda.device_count() < 1):
            raise RuntimeError("CUDA device not found")
        actual = "gpu:0" if device == "gpu" else "cpu"
        paddle.set_device(actual)
        tensor = paddle.full([2, 2], 3.0)
        if float((tensor @ tensor).numpy()[0, 0]) != 18 or (device == "gpu" and "gpu" not in str(tensor.place).lower()):
            raise RuntimeError("Paddle device check failed")
        del tensor
        cfg = dict(device=actual, use_doc_orientation_classify=False, use_doc_unwarping=False)
        if device == "cpu":
            cfg["enable_mkldnn"] = False
        if engine == "vl":
            pipe = PaddleOCRVL(**cfg, pipeline_version="v1.8")
        else:
            cfg["use_textline_orientation"] = False
            cls = PaddleOCR if engine == "ocr" else PPStructureV3
            pipe = cls(**cfg)
        send("ready", device=actual, ms=round(1000 * (time.perf_counter() - begin)))
    except Exception as exc:
        send("error", code="backend", message=f"{device.upper()} 初始化失败（{type(exc).__name__}）。")
        return 4

    stream = sys.stdin.buffer
    while True:
        line = stream.readline(16385)
        if not line:
            return 0
        try:
            h = json.loads(line)
            if h.get("warmup") is True:
                # Run the real pipeline on generated pixels; never publish warmup text.
                try:
                    import cv2
                    paper = np.full((160, 640, 3), 255, dtype=np.uint8)
                    cv2.putText(paper, "Local OCR 123", (20, 95), cv2.FONT_HERSHEY_SIMPLEX,
                                1.6, (0, 0, 0), 3, cv2.LINE_AA)
                    list(pipe.predict(paper))
                    if device == "gpu":
                        paddle.device.synchronize()
                except Exception:
                    send("warmed", job=h["job"], ok=False)
                else:
                    send("warmed", job=h["job"], ok=True)
                continue
            total, raw = None, None
            if h.get("pdf") is not None:
                from pdfinput import render
                try:
                    array, total = render(h["pdf"], int(h["page"]))
                except Exception as exc:
                    send("error", code="pdf", message=f"无法读取或渲染该页（{type(exc).__name__}）。")
                    return 7
            else:
                rows, cols, stride = [int(h[key]) for key in ("rows", "cols", "stride")]
                if not (0 < rows and 0 < cols and rows * cols <= LIMIT and cols * 3 <= stride <= cols * 3 + 3):
                    raise ValueError("Bad image geometry")
                raw = stream.read(rows * stride)
                if len(raw) != rows * stride:
                    return 5
                array = np.frombuffer(raw, dtype=np.uint8).reshape(rows, stride)[:, :cols * 3].reshape(rows, cols, 3)
        except (ValueError, TypeError, KeyError):
            send("error", code="input", message="图片传输格式错误。")
            return 5
        try:
            t = time.perf_counter()
            if h.get("enhance") is True:
                from review import improve
                array = improve(array)
            results = list(pipe.predict(np.ascontiguousarray(array)))
            if device == "gpu":
                paddle.device.synchronize()
            data = normalize(engine, results)
            send("result", job=h["job"], ms=round(1000 * (time.perf_counter() - t)), pdf_total=total, **data)
        except Exception as exc:
            summary = str(exc).casefold()
            exhausted = any(s in summary for s in ("out of memory", "resourceexhausted", "resource exhausted"))
            code = "backend" if exhausted or "cuda" in summary or "cudnn" in summary else "inference"
            send("error", code=code, message=f"{device.upper()} " + (
                "显存或内存不足。" if exhausted else f"识别失败（{type(exc).__name__}）。"
            ))
            return 6
        finally:
            del raw, array


if __name__ == "__main__":
    raise SystemExit(main())
