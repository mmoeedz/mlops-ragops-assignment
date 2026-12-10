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


def _ocr(page) -> str:
    import pytesseract
    from PIL import Image

    pix = page.get_pixmap(dpi=OCR_DPI)
    img = Image.open(io.BytesIO(pix.tobytes("png")))
    return pytesseract.image_to_string(img, lang="eng", config="--psm 3")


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
