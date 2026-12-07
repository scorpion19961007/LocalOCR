"""Atomic TXT, DOCX and XLSX writer in the existing CPU-side interpreter."""
import json
import os
from pathlib import Path
import re
import site
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tables import Table

MAX_PAYLOAD = 48 * 2**20


def clean(text):
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]", "", text)


def workbook(dest, source, translation, tables):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "文字结果"
    headers = ("识别原文", "译文")
    layout = Alignment(wrap_text=True, vertical="center")

    def put(ws, r, c, text, header=False):
        cell = ws.cell(r, c)
        cell.value = clean(text)
        # Force inline string semantics, including source that begins with '=', '=HYPERLINK()', etc.
        cell.data_type = "s"
        cell.alignment = layout
        if header:
            cell.fill = PatternFill("solid", fgColor="173D3A")
            cell.font = Font(name="Microsoft YaHei", bold=True, color="FFFFFF")
        else:
            cell.font = Font(name="Microsoft YaHei", size=10)

    for col, (label, content) in enumerate(zip(headers, (source, translation)), 1):
        put(sheet, 1, col, label, True)
        sheet.column_dimensions[get_column_letter(col)].width = 64
        row = 2
        for line in content.split("\n"):
            for start in range(0, max(1, len(line)), 4_000):
                put(sheet, row, col, line[start:start+4_000])
                row += 1
    sheet.freeze_panes = "A2"
    for i, table in enumerate(tables, 1):
        ws = book.create_sheet(f"表格{i}")
        for r, c, rows, cols, text in table.cells:
            if len(clean(text)) > 32767:
                raise ValueError("识别表格包含超过 Excel 单元格长度上限的内容；可导出为 Word 或 TXT。")
            put(ws, r, c, text, r == 1)
            if rows > 1 or cols > 1:
                ws.merge_cells(start_row=r, start_column=c, end_row=r+rows-1, end_column=c+cols-1)
        for c in range(1, table.size[1]+1):
            ws.column_dimensions[get_column_letter(c)].width = 23
        ws.freeze_panes = "A2"
        ws.sheet_view.showGridLines = True
    book.save(dest)


def document(dest, source, translation, tables):
    from docx import Document
    from docx.oxml.ns import qn
    from docx.shared import Pt

    doc = Document()
    normal = doc.styles["Normal"]
    normal.font.name = "Microsoft YaHei"
    normal.font.size = Pt(10)
    normal.element.get_or_add_rPr().rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    doc.add_heading("Local OCR 识别结果", level=1)
    for label, content in (("识别原文", source), ("译文", translation)):
        if content:
            doc.add_heading(label, level=2)
            for paragraph in content.split("\n"):
                doc.add_paragraph(clean(paragraph))
    for i, table in enumerate(tables, 1):
        doc.add_heading(f"结构化表格 {i}", level=2)
        nr, nc = table.size
        if nc > 26 or nr * nc > 6000:
            raise ValueError("表格太宽或太大，请使用 XLSX 或 TXT 导出。")
        t = doc.add_table(rows=nr, cols=nc)
        t.style = "Table Grid"
        for r, c, rows, cols, text in table.cells:
            cell = t.cell(r-1, c-1)
            if rows > 1 or cols > 1:
                cell = cell.merge(t.cell(r+rows-2, c+cols-2))
            cell.text = clean(text)
    doc.save(dest)


def write(payload, destination, staged):
    flavor = destination.suffix.lower()
    if flavor not in {".txt", ".docx", ".xlsx"} or staged.parent != destination.parent:
        raise ValueError("导出格式或暂存位置无效。")
    source, translation = payload["source"], payload["translation"]
    if not source.strip() and not translation.strip():
        raise ValueError("没有可导出的文字。")
    try:
        if flavor == ".txt":
            staged.write_text("识别原文\n" + source + ("\n\n译文\n" + translation if translation else "") + "\n",
                              encoding="utf-8")
        else:
            tables = []
            for raw in payload.get("tables", []):
                table = Table(raw)
                if table.cells:
                    tables.append(table)
            (workbook if flavor == ".xlsx" else document)(staged, source, translation, tables)
        os.replace(staged, destination)
    finally:
        staged.unlink(missing_ok=True)


def main():
    venv, filename, scratch = sys.argv[1:]
    sys.prefix = sys.exec_prefix = venv
    site.addsitedir(str(Path(venv) / "Lib" / "site-packages"))
    try:
        data = sys.stdin.buffer.read(MAX_PAYLOAD + 1)
        if len(data) > MAX_PAYLOAD:
            raise ValueError("导出内容超出大小限制。")
        write(json.loads(data), Path(filename), Path(scratch))
        return 0
    except (OSError, ValueError) as exc:
        sys.stderr.buffer.write(str(exc).encode("utf-8", errors="replace")[:600])
        return 1
    except Exception as exc:
        sys.stderr.buffer.write(f"写入导出文件失败（{type(exc).__name__}）。".encode("utf-8"))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
