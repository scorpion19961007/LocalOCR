"""Bounded HTML table layout from validated recognition output; no active XML/HTML."""
from html.parser import HTMLParser


class Table(HTMLParser):
    def __init__(self, markup):
        super().__init__(convert_charrefs=True)
        self.cells = []
        self.row = self.column = 0
        self.depth = 0
        self.active = False
        self.occupied = set()
        self.pending = None
        self.feed(markup)
        self.close()
        self._close_cell()

    @staticmethod
    def span(attrs, key):
        value = dict(attrs).get(key)
        if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or len(value) > 3:
            return 1
        return max(1, int(value))

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            if self.depth > 1:
                raise ValueError("暂不支持嵌套表格，文件未生成。")
        elif tag == "tr" and self.depth:
            self._close_cell()
            self.row += 1
            self.column = 1
            self.active = True
        elif tag in {"td", "th"} and self.active:
            self._close_cell()
            rows, cols = self.span(attrs, "rowspan"), self.span(attrs, "colspan")
            if self.row + rows > 501 or cols > 100:
                raise ValueError("表格过大，文件未生成。")
            while self.column <= 100:
                area = {(y, x) for y in range(self.row, self.row + rows)
                        for x in range(self.column, self.column + cols)}
                if self.occupied.isdisjoint(area):
                    break
                self.column += 1
            if self.column + cols > 101:
                raise ValueError("表格列数过大，文件未生成。")
            self.occupied.update(area)
            self.pending = (self.row, self.column, rows, cols, [])
            self.column += cols
        elif tag == "br" and self.pending:
            self.pending[-1].append("\n")

    def handle_endtag(self, tag):
        if tag in {"td", "th", "tr", "table"}:
            self._close_cell()
        if tag in {"tr", "table"}:
            self.active = False
        if tag == "table" and self.depth:
            self.depth -= 1

    def handle_data(self, data):
        if self.pending:
            self.pending[-1].append(data)

    def _close_cell(self):
        if self.pending:
            r, c, rows, cols, bits = self.pending
            self.cells.append((r, c, rows, cols, "".join(bits).strip()))
            self.pending = None

    @property
    def size(self):
        return (max((y for y, _ in self.occupied), default=0), max((x for _, x in self.occupied), default=0))
