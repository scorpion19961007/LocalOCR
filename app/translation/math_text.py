"""Keep recognized LaTeX outside both translation engines."""
from dataclasses import dataclass
import re


LATEX = re.compile(
    r"(?<!\\)\$\$[\s\S]+?(?<!\\)\$\$"
    r"|(?<!\\)\\\[[\s\S]+?(?<!\\)\\\]"
    r"|(?<!\\)\\\([^\r\n]+?(?<!\\)\\\)"
    r"|\\begin\{(?P<env>(?:equation|align|gather|multline|split|aligned|[bpvBV]?matrix|cases)\*?)\}"
    r"[\s\S]+?\\end\{(?P=env)\}"
    r"|(?<![\\$])\$(?!\$)(?:\\[^\r\n]|[^\\$\r\n])+?(?<!\\)\$(?![$\d])"
)
LETTER = re.compile(r"[^\W\d_]")
BARE = re.compile(
    r"(?m)^[ \t]*(?:[A-Za-z](?:\([A-Za-z]\))?[ \t]*=[ \t]*)?"
    r"\\(?:int|iint|iiint|oint|frac|dfrac|tfrac|sqrt|sum|prod|lim|left|begin)(?![A-Za-z])[^\r\n]+"
)


@dataclass(frozen=True)
class ProtectedMath:
    layout: tuple[str | None, ...]
    prose: tuple[str, ...]

    def restore(self, translations):
        if (not isinstance(translations, list) or len(translations) != len(self.prose)
                or any(not isinstance(text, str) or not text.strip() for text in translations)):
            raise ValueError("公式两侧的译文未完整返回。")
        values = iter(translations)
        return "".join(next(values).strip() if part is None else part for part in self.layout)


def formula_spans(text, known=()):
    ranges = sorted([*known, *(match.span() for match in LATEX.finditer(text)),
                     *(match.span() for match in BARE.finditer(text))])
    spans = []
    for left, right in ranges:
        if spans and left < spans[-1][1]:
            spans[-1] = (spans[-1][0], max(spans[-1][1], right))
        else:
            spans.append((left, right))
    return spans


def protect(text, known=()):
    spans = formula_spans(text, known)
    if not spans:
        return None
    layout, prose = [], []

    def add_prose(part):
        if not LETTER.search(part):
            layout.append(part)
            return
        start, end = len(part) - len(part.lstrip()), len(part.rstrip())
        layout.extend((part[:start], None, part[end:]))
        prose.append(part[start:end])

    start = 0
    for left, right in spans:
        add_prose(text[start:left])
        layout.append(text[left:right])
        start = right
    add_prose(text[start:])
    return ProtectedMath(tuple(layout), tuple(prose))
