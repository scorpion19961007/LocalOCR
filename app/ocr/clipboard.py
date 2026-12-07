"""Publish OCR text and optional safe table markup through Qt clipboard."""
from html import escape
from html.parser import HTMLParser

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QGuiApplication


class Tables(HTMLParser):
    allowed = {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "br"}

    def __init__(self):
        super().__init__()
        self.out = []

    def handle_starttag(self, tag, attrs):
        if tag in self.allowed:
            spans = []
            for k, v in attrs:
                if tag in {"td", "th"} and k in ("rowspan", "colspan") and v and v.isascii() and v.isdecimal():
                    if len(v) <= 3 and 1 <= int(v) <= 100:
                        spans.append(f' {k}="{int(v)}"')
            self.out.append("<" + tag + "".join(spans) + ">")

    def handle_endtag(self, tag):
        if tag in self.allowed and tag != "br":
            self.out.append(f"</{tag}>")

    def handle_data(self, data):
        self.out.append(escape(data))


def content(text, tables=(), rich=()):
    mime = QMimeData()
    mime.setText(text)
    if tables:
        markup = []
        for block in rich or [{"table": html} for html in tables]:
            if isinstance(block.get("table"), str):
                safe = Tables()
                safe.feed(block["table"])
                safe.close()
                markup.extend(safe.out)
            elif isinstance(block.get("text"), str):
                markup.append("<p>" + escape(block["text"]).replace("\n", "<br>") + "</p>")
        mime.setHtml("<html><body>" + "".join(markup) + "</body></html>")
    return mime


def publish(text, tables=(), rich=()):
    clipboard = QGuiApplication.clipboard()
    clipboard.setMimeData(content(text, tables, rich))
    return clipboard.ownsClipboard()
