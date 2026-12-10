"""Text cleaning, section detection and token-window chunking.

Pure functions (no I/O) so they are unit-tested and shared by the ingestion
workers and the evaluation experiments."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_HEADING_RE = re.compile(
    r"^(?:section|part|chapter|clause|schedule|annexure|appendix)\b[\s\w\-–:.()]{0,80}$"
    r"|^(?:[IVX]+|\d+(?:\.\d+)*|[A-H])[.)]\s+[A-Z][A-Za-z ,&/\-()']{2,80}$",
    re.I,
)
_CAPS_HEADING = re.compile(r"^[A-Z0-9][A-Z0-9 ,&/\-()'.:]{3,80}$")


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = text.replace("­", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)          # de-hyphenate line breaks
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[^\S\n]*[•▪●◦]\s*", "\n• ", text)      # normalise bullets
    return text.strip()


def is_heading(line: str) -> bool:
    s = line.strip()
    if len(s) < 4 or len(s) > 90 or s.endswith((",", ";")):
        return False
    if _HEADING_RE.match(s):
        return True
    letters = [c for c in s if c.isalpha()]
    return bool(_CAPS_HEADING.match(s)) and len(letters) >= 4 and sum(c.isupper() for c in letters) / len(letters) > 0.85


@dataclass
class Chunk:
    index: int
    text: str
    page: int
    pages: list[int]
    section: str
    n_tokens: int


@dataclass
class _Tok:
    ids: list[int] = field(default_factory=list)
    page: list[int] = field(default_factory=list)
    section: list[str] = field(default_factory=list)


def chunk_pages(pages: list[tuple[int, str]], encoder, chunk_size: int = 512, overlap: float = 0.1,
                default_section: str = "General") -> list[Chunk]:
    """Split (page_no, text) pages into overlapping windows of `chunk_size` tokens.

    Every token remembers its page and the most recent heading, so each chunk
    carries page + section metadata. `overlap` is a fraction (0, 0.1, 0.2)."""
    if chunk_size < 16:
        raise ValueError("chunk_size too small")
    if not 0 <= overlap < 1:
        raise ValueError("overlap must be in [0, 1)")
    toks = _Tok()
    section = default_section
    for page_no, text in pages:
        for line in clean_text(text).split("\n"):
            if not line.strip():
                continue
            if is_heading(line):
                section = line.strip().rstrip(":")[:80]
            ids = encoder.encode(line + "\n")
            toks.ids.extend(ids)
            toks.page.extend([page_no] * len(ids))
            toks.section.extend([section] * len(ids))
    n = len(toks.ids)
    if n == 0:
        return []
    step = max(1, chunk_size - int(chunk_size * overlap))
    chunks: list[Chunk] = []
    start = 0
    while start < n:
        end = min(start + chunk_size, n)
        text = encoder.decode(toks.ids[start:end]).strip()
        if text:
            pages_in = sorted(set(toks.page[start:end]))
            chunks.append(Chunk(index=len(chunks), text=text, page=toks.page[start], pages=pages_in,
                                section=toks.section[start], n_tokens=end - start))
        if end == n:
            break
        start += step
    return chunks
