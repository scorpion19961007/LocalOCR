"""Render one local PDF page at a time inside the existing OCR worker."""
import math
from pathlib import Path

MAX_PAGES = 200
MAX_DOCUMENTS = 10
MAX_FILE_BYTES = 256 * 2**20


def render(path, index):
    import numpy as np
    from pypdfium2 import PdfDocument

    source = Path(path)
    if source.suffix.lower() != ".pdf" or not source.is_file() or source.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("PDF 无效或超过 256 MiB。")
    doc = PdfDocument(source)
    try:
        count = len(doc)
        if not 1 <= count <= MAX_PAGES or not 0 <= index < count:
            raise ValueError("页数超出限制（每份最多 200 页）或页码无效。")
        page = doc[index]
        try:
            width, height = page.get_size()
            if not all(math.isfinite(n) and 0 < n < 100_000 for n in (width, height)):
                raise ValueError("页面尺寸无效。")
            scale = min(180 / 72, math.sqrt(15_000_000 / (width * height)), 7500 / max(width, height))
            if math.ceil(scale * width) * math.ceil(scale * height) > 16_000_000:
                raise ValueError("页面栅格超过像素限制。")
            bitmap = page.render(scale=scale, rev_byteorder=True, may_draw_forms=False)
            try:
                pixels = np.asarray(bitmap.to_pil().convert("RGB"))[:, :, ::-1].copy()
                return pixels, count
            finally:
                bitmap.close()
        finally:
            page.close()
    finally:
        doc.close()
