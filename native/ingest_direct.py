"""Native (no Docker, no Redis) ingestion: runs the same parse -> chunk -> embed -> upsert
pipeline as services/ingestion/worker.py, in-process, with the same SHA-256 duplicate prevention
and versioning. Embeddings come from the running embedding service.

  python native/ingest_direct.py [--collection policies] [--chunk-size 512] [--overlap 0.1] [files...]
"""
import argparse
import glob
import hashlib
import os
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "common"), str(ROOT / "services" / "ingestion")]
os.environ.setdefault("QDRANT_URLS", "http://localhost:6333")
os.environ.setdefault("CATALOG_PATH", str(ROOT / "data" / "raw" / "catalog.json"))
os.environ.setdefault("QDRANT_SHARDS", "1")
os.environ.setdefault("QDRANT_REPLICATION", "1")

import httpx  # noqa: E402
import tiktoken  # noqa: E402
from qdrant_client import models  # noqa: E402

from chunking import chunk_pages  # noqa: E402
from common_ingest import doc_title, ensure_collection  # noqa: E402
from parsing import InvalidDocument, parse_pdf  # noqa: E402
from rag_common.qdrant_pool import QdrantPool  # noqa: E402

EMBEDDING_URL = os.getenv("EMBEDDING_URL", "http://localhost:8001")
NS = uuid.UUID("6f1c2a52-7c43-4c1e-9a77-0b1f3f6c2b10")  # same namespace as the worker


def embed(texts):
    dense, sparse = [], []
    for i in range(0, len(texts), 32):
        r = httpx.post(f"{EMBEDDING_URL}/embed", json={"texts": texts[i:i + 32], "kind": "passage", "sparse": True}, timeout=120)
        r.raise_for_status()
        d = r.json()
        dense += d["dense"]
        sparse += d["sparse"]
    return dense, sparse


def ingest(path, collection, chunk_size, overlap, pool, enc):
    t0 = time.perf_counter()
    name = os.path.basename(path)
    data = open(path, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    if pool.call(lambda c: c.collection_exists(collection)):
        n = pool.call(lambda c: c.count(collection, count_filter=models.Filter(must=[
            models.FieldCondition(key="doc_hash", match=models.MatchValue(value=sha))]), exact=True)).count
        if n:
            print(f"[duplicate] {name}: already indexed ({n} points) - skipped")
            return 0
    try:
        pages, stats = parse_pdf(data)
    except InvalidDocument as exc:
        print(f"[failed] {name}: {exc}")
        return 0
    title, product = doc_title(name)
    chunks = chunk_pages(pages, enc, chunk_size=chunk_size, overlap=overlap)
    dense, sparse = embed([f"{title} | {c.section}\n{c.text}" for c in chunks])
    pool.call(lambda c: ensure_collection(c, collection, len(dense[0])))
    now = time.time()
    pts = [models.PointStruct(
        id=str(uuid.uuid5(NS, f"{sha}:{chunk_size}:{overlap}:{c.index}")),
        vector={"dense": dense[i], "sparse": models.SparseVector(**sparse[i])},
        payload={"doc_id": sha[:16], "doc_hash": sha, "doc_name": title, "file_name": name, "product": product,
                 "page": c.page, "pages": c.pages, "section": c.section, "chunk_index": c.index,
                 "n_tokens": c.n_tokens, "chunk_size": chunk_size, "overlap": overlap, "text": c.text, "ingested_at": now})
        for i, c in enumerate(chunks)]
    for i in range(0, len(pts), 64):
        pool.call(lambda cl, b=pts[i:i + 64]: cl.upsert(collection, points=b, wait=True))
    old = models.Filter(must=[models.FieldCondition(key="file_name", match=models.MatchValue(value=name))],
                        must_not=[models.FieldCondition(key="doc_hash", match=models.MatchValue(value=sha))])
    pool.call(lambda c: c.delete(collection, points_selector=models.FilterSelector(filter=old), wait=True))
    dt = time.perf_counter() - t0
    print(f"[indexed] {name}: {stats['page_count']} pages ({stats['ocr_pages']} OCR), {len(pts)} chunks, "
          f"{dt:.1f}s ({len(pts) / dt:.1f} chunks/s)")
    return len(pts)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--collection", default="policies")
    ap.add_argument("--chunk-size", type=int, default=512)
    ap.add_argument("--overlap", type=float, default=0.1)
    a = ap.parse_args()
    files = a.files or sorted(glob.glob(str(ROOT / "data" / "raw" / "*.pdf")))
    pool, enc = QdrantPool(), tiktoken.get_encoding("cl100k_base")
    total = sum(ingest(f, a.collection, a.chunk_size, a.overlap, pool, enc) for f in files)
    print(f"done: {total} chunks indexed")
