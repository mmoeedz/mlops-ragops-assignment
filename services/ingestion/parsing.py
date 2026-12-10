"""PDF parsing with OCR fallback for scanned pages (several UBL policy wordings
are image-only PDFs)."""
from __future__ import annotations

import io
import os

import fitz  # PyMuPDF

OCR_ENABLED = os.getenv("OCR_ENABLED", "true").lower() == "true"
OCR_DPI = int(os.getenv("OCR_DPI", "220"))
MIN_PAGE_CHARS = int(os.getenv("MIN_PAGE_CHARS", "80"))


class InvalidDocument(Exception):
    """Raised for files that cannot be parsed as a PDF or contain no text."""


_rapid = None


def _ocr(page) -> str:
    """Tesseract when installed (Docker image); otherwise RapidOCR (pure pip, used for native runs)."""
    from PIL import Image

    pix = page.get_pixmap(dpi=OCR_DPI)
    png = pix.tobytes("png")
    try:
        import pytesseract

        return pytesseract.image_to_string(Image.open(io.BytesIO(png)), lang="eng", config="--psm 3")
    except Exception:  # pytesseract missing or tesseract binary not found
        global _rapid
        from rapidocr_onnxruntime import RapidOCR

        _rapid = _rapid or RapidOCR()
        result, _ = _rapid(png)
        if not result:
            return ""
        # result rows: [box, text, score]; sort into reading order (top->bottom, left->right)
        rows = sorted(result, key=lambda r: (round(r[0][0][1] / 12), r[0][0][0]))
        lines, last_y, cur = [], None, []
        for box, text, _score in rows:
            y = round(box[0][1] / 12)
            if last_y is not None and y != last_y:
                lines.append(" ".join(cur))
                cur = []
            cur.append(text)
            last_y = y
        if cur:
            lines.append(" ".join(cur))
        return "\n".join(lines)


def parse_pdf(data: bytes) -> tuple[list[tuple[int, str]], dict]:
    """Return [(page_number, text)] and parse statistics."""
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise InvalidDocument(f"not a readable PDF: {exc}") from exc
    if doc.page_count == 0:
        raise InvalidDocument("PDF has no pages")
    pages, ocr_pages = [], 0
    for i, page in enumerate(doc, start=1):
        text = page.get_text("text") or ""
        if len(text.strip()) < MIN_PAGE_CHARS and OCR_ENABLED:
            try:
                ocr_text = _ocr(page)
                if len(ocr_text.strip()) > len(text.strip()):
                    text, ocr_pages = ocr_text, ocr_pages + 1
            except Exception:
                pass  # keep whatever text we have; the page is logged as low-text
        pages.append((i, text))
    total_chars = sum(len(t.strip()) for _, t in pages)
    if total_chars < 50:
        raise InvalidDocument("no extractable text")
    meta = doc.metadata or {}
    return pages, {"page_count": doc.page_count, "ocr_pages": ocr_pages, "chars": total_chars,
                   "title": meta.get("title") or ""}
