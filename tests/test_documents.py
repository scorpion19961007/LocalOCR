"""Real raster PDF through PP-StructureV3 and independent OOXML export checks."""
from pathlib import Path
import subprocess
import tempfile
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.settings import Settings
from app.ui.window import MainWindow, app_icon
from tests.test_desktop import until

ROOT = Path(__file__).resolve().parents[1]
CPU = ROOT / "work" / "ocr-cpu" / "Scripts" / "python.exe"
WORD = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
SHEET = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def samples(d):
    rendered = d / "render.png"
    image = QImage(950, 120, QImage.Format.Format_RGB32)
    image.fill(QColor("white"))
    with QPainter(image) as paint:
        paint.setFont(QFont("Arial", 24))
        paint.drawText(QRect(15, 15, 900, 85), 0, "The second page contains inspection results.")
    assert image.save(str(rendered))
    table = ROOT / "work" / "samples" / "table_recognition.jpg"
    good, second = d / "scan.pdf", d / "appendix.pdf"
    subprocess.run([str(CPU), "-c", """
from PIL import Image
from pypdfium2 import PdfDocument
from sys import argv
a, b = (Image.open(p).convert('RGB') for p in argv[1:3])
a.save(argv[3], save_all=True, append_images=[b], resolution=180, quality=97)
a.save(argv[4], resolution=180, quality=97)
with PdfDocument(argv[3]) as doc:
    assert len(doc)==2
    for page in doc:
        text = page.get_textpage()
        try:
            assert text.count_chars()==0
        finally:
            text.close()
            page.close()
""", str(table), str(rendered), str(good), str(second)], check=True, timeout=20)
    return good, second


def inspect_exports(files):
    txt, docx, xlsx = files
    assert "inspection results" in txt.read_text(encoding="utf-8")
    with ZipFile(docx) as book:
        root = ET.fromstring(book.read("word/document.xml"))
        assert any(node.attrib.get("{" + WORD["w"] + "}val") == "4"
                   for node in root.findall(".//w:gridSpan", WORD))
        assert len(root.findall(".//w:tbl", WORD)) >= 2
    with ZipFile(xlsx) as book:
        xml = [ET.fromstring(book.read(f)) for f in book.namelist() if f.startswith("xl/worksheets/sheet")]
        assert any(n.attrib["ref"] == "A1:D1" for page in xml for n in page.findall(".//s:mergeCell", SHEET))
        assert all(page.find(".//s:f", SHEET) is None for page in xml)


def main():
    app = QApplication(["test_documents"])
    app.setApplicationName("LocalOCR")
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(dir=ROOT / "work") as scratch:
        d = Path(scratch)
        good, second = samples(d)
        prefs = Settings(d / "prefs.json")
        prefs.save(auto_copy=False, device="gpu", model="structure")
        win = MainWindow(prefs, app_icon())
        win.show()
        try:
            win._submit_pdf([str(good), str(second)])
            until(app, lambda: win.ocr.request is None, win.state_label.text(), 150)
            result = win.last_result
            assert result, win.state_label.text()
            text = win.source.toPlainText()
            assert result["pages"] == 3 and text.index("PDF 1 · 第 1 页") < text.index(
                "PDF 1 · 第 2 页") < text.index("PDF 2 · 第 1 页"), text[:200]
            assert "inspection results" in text.lower() and len(result["tables"]) >= 2, text[:600]
            identify = result["id"]
            assert win.history.load(identify)["pages"] == 3
            print(f"PASS actual raster PDF batch (2 files / 3 pages, {len(result['tables'])} tables), PDF order and local history", flush=True)

            files = [d / f"review.{ext}" for ext in ("txt", "docx", "xlsx")]
            signals = []
            win.exporter.finished.connect(signals.append)
            for dest in files:
                win._export_file(dest)
                until(app, lambda: win.exporter.tasks.available, win.state_label.text(), 50)
                assert dest.is_file() and signals[-1], win.state_label.text()
            inspect_exports(files)
            print("PASS real TXT/DOCX/XLSX reopen, OCR merged header in both OOXML formats", flush=True)

            formula = d / "literal.xlsx"
            win.exporter.start(formula, {"source": "=1+2", "translation": "",
                                         "tables": ["<table><tr><td>=HYPERLINK(&quot;example&quot;)</td></tr></table>"]})
            until(app, lambda: win.exporter.tasks.available, win.state_label.text(), 50)
            with ZipFile(formula) as book:
                sheets = [ET.fromstring(book.read(f)) for f in book.namelist() if f.startswith("xl/worksheets/sheet")]
                assert len(sheets) == 2 and all(s.find(".//s:f", SHEET) is None for s in sheets)
                assert sheets[0].find(".//s:t[.='=1+2']", SHEET) is not None
            original = formula.read_bytes()
            win.exporter.start(formula, {"source": "keep original file", "translation": "",
                                         "tables": ["<table><tr><td colspan='101'>oversize</td></tr></table>"]})
            until(app, lambda: win.exporter.tasks.available, win.state_label.text(), 50)
            assert not signals[-1] and formula.read_bytes() == original
            print("PASS Excel literal formula text and failed export leaves prior file byte-identical", flush=True)

            broken = d / "broken.pdf"
            broken.write_bytes(b"%PDF-1.4\ncorrupt\n")
            win._submit_pdf([str(second), str(broken)])
            until(app, lambda: win.ocr.request is None, win.state_label.text(), 120)
            assert "broken.pdf" in win.state_label.text() and "第 1 页" in win.state_label.text()
            assert win.last_result["id"] == identify and len(win.history.list()) == 1
            win._submit_pdf([str(good), str(second)])
            until(app, lambda: win.ocr.waiting is not None, win.state_label.text(), 100)
            QTest.keyClick(win, Qt.Key.Key_Escape)
            until(app, lambda: win.ocr.process is None, "cancel did not retire process", 15)
            assert win.last_result["id"] == identify and len(win.history.list()) == 1
            print("PASS real corrupt PDF pinpoints file/page and Esc discards entire pending batch", flush=True)

            win._set_top(True)
            assert win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
            win._set_top(False)
            assert not win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
            print("PASS result window always-on-top toggle", flush=True)
        finally:
            win.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
