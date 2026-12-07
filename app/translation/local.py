"""Local bidirectional Chinese/English translation with CTranslate2 MarianMT."""
import json
from pathlib import Path
import re
import site
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parents[1]))
from assets import MODEL, MODEL_ZH, check
from glossary import Terms, parse

MAX_TEXT = 12_000
HAN = re.compile(r"[\u3400-\u9fff\U00020000-\U000323af]")
ASCII_LETTER = re.compile(r"[A-Za-z]")
KANA_HANGUL = re.compile(r"[\u3040-\u30ff\uac00-\ud7af]")


def language(text, source="auto"):
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_TEXT:
        raise ValueError("请输入有效原文，单次最多 12000 字符。")
    if source in ("en", "zh"):
        return source
    if source != "auto":
        raise ValueError("当前离线翻译支持中文和英语。")
    han, latin = len(HAN.findall(text)), len(ASCII_LETTER.findall(text))
    other = len(KANA_HANGUL.findall(text))
    if other and other * 2 >= max(han, latin):
        raise ValueError("检测到以日文或韩文为主；离线翻译目前支持中文和英文。")
    if han and han * 3 >= latin:
        return "zh"
    if latin:
        # Short screenshots (e.g. OK, labels, identifiers) rarely give a useful
        # classifier confidence. Use Latin-vs-Han for these rather than rejecting.
        if latin >= 24 and len(text.split()) >= 5 and not han:
            from py3langid.langid import LanguageIdentifier, MODEL_FILE
            detector = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True, min_confidence=0.95)
            code, confidence = detector.classify(text)
            if code not in ("en", "und") and confidence >= 0.95:
                raise ValueError(f"检测到非中英文（{code}）；如需覆盖可手动指定原文语言。")
        return "en"
    raise ValueError("未找到可判定的中英文文字；纯数字或符号不需要翻译。")


class Marian:
    def __init__(self, model=MODEL, direction="en-zh"):
        import ctranslate2
        import sentencepiece as spm

        check(model, direction)
        self.src = spm.SentencePieceProcessor(model_file=str(model / "source.spm"))
        self.dst = spm.SentencePieceProcessor(model_file=str(model / "target.spm"))
        self.engine = ctranslate2.Translator(str(model), device="cpu", compute_type="int8",
                                            intra_threads=4, inter_threads=1)
        self.source_language = "en" if direction == "en-zh" else "zh"
        self.prefix = [">>cmn_Hans<<"] if direction == "en-zh" else []

    def translate(self, text, source="auto", glossary=""):
        if language(text, source) != self.source_language:
            raise ValueError("原文语言与已加载的离线模型方向不符。")
        if self.source_language == "zh":
            return self._infer(text), 0
        terms = Terms(parse(glossary)[1])
        tags, fragments, serial = {}, [], 0
        for segment, literal in terms.segments(text):
            if literal:
                # Keep full sentence context. Use the preferred terms only if the
                # model preserves each marker exactly once, otherwise retry without tags.
                if len(tags) >= 100:
                    return self._infer(text), -1
                serial += 1
                tag = f"[T{serial:03d}]"
                while tag in text:
                    serial += 1
                    tag = f"[T{serial:03d}]"
                tags[tag] = segment
                segment = tag
            fragments.append(segment)
        if not tags:
            return self._infer(text), 0
        predicted = self._infer("".join(fragments))
        if any(predicted.count(tag) != 1 for tag in tags):
            return self._infer(text), -1
        keys = re.compile("|".join(map(re.escape, tags)))
        return keys.sub(lambda match: tags[match[0]], predicted), len(tags)

    def _infer(self, text):
        rows, requests = [], []
        for line in text.split("\n"):
            group = []
            parts = re.split(r"(?<=[。！？])\s*|(?<=[.!?])\s+", line.strip()) if line.strip() else ()
            for part in filter(None, parts):
                tokens = self.src.encode(part, out_type=str)
                for i in range(0, len(tokens), 256):
                    group.append(len(requests))
                    # The conversion disables automatic EOS on the source.
                    requests.append(self.prefix + tokens[i:i+256] + ["</s>"])
            rows.append(group)
        if not requests or len(requests) > 160:
            raise ValueError("原文分段过多，请分批翻译。")
        responses = self.engine.translate_batch(requests, beam_size=3, max_batch_size=12,
                                                 max_input_length=258, max_decoding_length=320)
        translated = [self.dst.decode(item.hypotheses[0]) for item in responses]
        separator = " " if self.source_language == "zh" else ""
        return "\n".join(separator.join(translated[i] for i in row) for row in rows).strip()


def main():
    venv = Path(sys.argv[1]).resolve()
    sys.prefix = sys.exec_prefix = str(venv)
    site.addsitedir(str(venv / "Lib" / "site-packages"))

    def deny(event, _):
        if event in ("socket.connect", "socket.getaddrinfo", "socket.gethostbyname", "socket.sendto"):
            raise OSError("Offline translation does not use the network")

    sys.addaudithook(deny)
    try:
        job = json.loads(sys.stdin.buffer.read(96 * 1024))
        segmented = "parts" in job
        parts = job["parts"] if segmented else [job["text"]]
        if (not isinstance(parts, list) or not 1 <= len(parts) <= 64
                or any(not isinstance(part, str) or not part.strip() for part in parts)):
            raise ValueError("无有效的待翻译文字。")
        source = language("\n".join(parts), job.get("source", "auto"))
        direction = "zh-en" if source == "zh" else "en-zh"
        target = "en" if source == "zh" else "zh-Hans"
        if job.get("target") not in ("auto", target):
            raise ValueError("离线目标语言应与原文方向相反。")
        index, default = (3, MODEL_ZH) if source == "zh" else (2, MODEL)
        directory = Path(sys.argv[index]).resolve() if len(sys.argv) > index else default
        if not directory.is_dir():
            raise ValueError(f"未安装{'中译英' if source == 'zh' else '英译中'}模型；请在「设置 → 准备离线翻译模型」安装。")
        marian = Marian(directory, direction)
        translated = [marian.translate(part, source, job.get("glossary", "")) for part in parts]
        output = [text for text, _ in translated]
        numbers = re.compile(r"\d+(?:[.,:/-]\d+)*")
        record = {"parts" if segmented else "text": output if segmented else output[0],
                  "language": source,
                  "glossary_hits": sum(max(0, hits) for _, hits in translated),
                  "glossary_missed": any(hits < 0 for _, hits in translated),
                  "review_numbers": any(numbers.findall(a) != numbers.findall(b) for a, b in zip(parts, output))}
    except (ValueError, OSError) as exc:
        record = {"error": str(exc)[:200]}
    except Exception as exc:
        record = {"error": f"离线翻译失败（{type(exc).__name__}）。"}
    sys.stdout.buffer.write(json.dumps(record, ensure_ascii=True).encode("ascii") + b"\n")


if __name__ == "__main__":
    main()
