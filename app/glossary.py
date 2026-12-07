"""Bounded local term rules: OCR aliases and offline translation equivalents."""
import re

STARTER = """ | pressure relief valve | 泄压阀
 | pressure vessel | 压力容器
 | centrifugal pump | 离心泵
 | differential pressure | 压差
 | tensile strength | 抗拉强度
 | thread pitch | 螺距
 | bearing clearance | 轴承间隙
 | flange | 法兰"""


def parse(text):
    if not isinstance(text, str) or len(text) > 6000:
        raise ValueError("词库最多 6000 个字符。")
    fixes, translations = {}, {}
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        items = [value.strip() for value in line.split("|")]
        if (i > 100 or len(items) != 3 or not items[1] or not (items[0] or items[2]) or
                any(len(value) > 100 or any(ord(ch) < 32 for ch in value) for value in items)):
            raise ValueError(f"词库第 {i} 行格式有误：误读 | 标准词 | 简中译法（首尾可留空，至少填一项）。")
        wrong, term, translation = items
        for mapping, key, value in ((fixes, wrong, term), (translations, term, translation)):
            if key and value:
                key = key.lower()
                if key in mapping and mapping[key] != value:
                    raise ValueError(f"词库第 {i} 行与已有规则冲突。")
                mapping[key] = value
    return fixes, translations


class Terms:
    def __init__(self, mapping):
        self.mapping = mapping
        tokens = sorted(mapping, key=len, reverse=True)
        edge = "[A-Za-z0-9_]"
        # Match longest first. Don't replace an ASCII identifier inside another identifier.
        parts = [(f"(?<!{edge})" if key[0].isascii() and (key[0].isalnum() or key[0] == "_") else "")
                 + re.escape(key)
                 + (f"(?!{edge})" if key[-1].isascii() and (key[-1].isalnum() or key[-1] == "_") else "")
                 for key in tokens]
        self.rx = re.compile("|".join(parts), re.ASCII | re.IGNORECASE) if parts else None

    def replace(self, text):
        remaining = max(0, 2_000_000 - len(text))

        def replacement(match):
            nonlocal remaining
            value = self.mapping[match[0].lower()]
            remaining -= len(value) - len(match[0])
            if remaining < 0:
                raise ValueError("词库展开过大；已保留原识别结果。")
            return value
        return self.rx.sub(replacement, text) if self.rx else text

    def segments(self, text):
        start = 0
        for match in self.rx.finditer(text) if self.rx else ():
            if match.start() > start:
                yield text[start:match.start()], False
            yield self.mapping[match[0].lower()], True
            start = match.end()
        if start < len(text):
            yield text[start:], False
