"""Ingestion worker (offline pipeline). Run N replicas; each pulls jobs from a
Redis queue (reliable BLMOVE pattern), so documents are indexed in parallel
and without touching the online query path.

parse (+OCR) -> clean -> chunk -> embed (embedding service) -> upsert Qdrant
Duplicate files (same SHA-256) are skipped; a new version of an existing file
name replaces the old version's points (incremental indexing)."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import signal
import socket
import time
import uuid

import httpx
import redis
import tiktoken
from prometheus_client import Counter, Gauge, Histogram, start_http_server
from qdrant_client import models

from chunking import chunk_pages
from common_ingest import (DEFAULT_CHUNK_SIZE, DEFAULT_COLLECTION, DEFAULT_OVERLAP, FAILED, PROCESSING, QUEUE,
                           doc_key, doc_title, ensure_collection, job_key)
from parsing import InvalidDocument, parse_pdf
from rag_common.logging_setup import log, request_id_var, setup_logging
from rag_common.qdrant_pool import QdrantPool

logger = setup_logging()

EMBEDDING_URL = os.getenv("EMBEDDING_URL", "http://lb:8081")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
EMBED_BATCH = int(os.getenv("EMBED_BATCH", "32"))
UPSERT_BATCH = int(os.getenv("UPSERT_BATCH", "64"))
HYBRID_INDEX = os.getenv("HYBRID_INDEX", "true").lower() == "true"
METRICS_PORT = int(os.getenv("METRICS_PORT", "9100"))
WORKER_ID = socket.gethostname()
POINT_NS = uuid.UUID("6f1c2a52-7c43-4c1e-9a77-0b1f3f6c2b10")

DOCS = Counter("ingestion_documents_total", "Documents processed", ["status"])
CHUNKS = Counter("ingestion_chunks_indexed_total", "Chunks indexed")
FAILURES = Counter("ingestion_failures_total", "Ingestion failures", ["reason"])
OCR_PAGES = Counter("ingestion_ocr_pages_total", "Pages that needed OCR")
DURATION = Histogram("ingestion_document_seconds", "Time to ingest one document",
                     buckets=(0.5, 1, 2, 5, 10, 20, 30, 60, 120, 300, 600))
STAGE = Histogram("ingestion_stage_seconds", "Ingestion stage time", ["stage"],
                  buckets=(0.05, 0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300))
QUEUE_LEN = Gauge("ingestion_queue_length", "Jobs waiting in the ingestion queue")
BUSY = Gauge("ingestion_worker_busy", "1 while this worker processes a job")

encoder = tiktoken.get_encoding("cl100k_base")
r = redis.Redis.from_url(REDIS_URL, decode_responses=True)
pool = QdrantPool(timeout=30)
http = httpx.Client(timeout=60)
_running = True


def _stop(*_):
    global _running
    _running = False
    log(logger, logging.INFO, "shutdown requested; finishing current job")


signal.signal(signal.SIGTERM, _stop)
signal.signal(signal.SIGINT, _stop)


def embed(texts: list[str]) -> tuple[list[list[float]], list[dict] | None]:
    dense, sparse = [], []
    for i in range(0, len(texts), EMBED_BATCH):
        batch = texts[i:i + EMBED_BATCH]
        for attempt in range(4):  # bounded retries with backoff
            try:
                resp = http.post(f"{EMBEDDING_URL}/embed", json={"texts": batch, "kind": "passage", "sparse": HYBRID_INDEX},
                                 headers={"X-Request-ID": request_id_var.get()})
                resp.raise_for_status()
                data = resp.json()
                break
            except (httpx.TransportError, httpx.HTTPStatusError) as exc:
                if attempt == 3:
                    raise
                log(logger, logging.WARNING, "embedding retry", attempt=attempt + 1, error=str(exc)[:200])
                time.sleep(0.5 * 2**attempt)
        dense.extend(data["dense"])
        if HYBRID_INDEX:
            sparse.extend(data["sparse"])
    return dense, (sparse if HYBRID_INDEX else None)


def update_job(job_id: str, **fields) -> None:
    r.hset(job_key(job_id), mapping={k: json.dumps(v) if isinstance(v, (list, dict)) else str(v) for k, v in fields.items()})
    r.expire(job_key(job_id), 7 * 86400)


def process(job: dict) -> None:
    job_id = job["job_id"]
    request_id_var.set(job_id)
    collection = job.get("collection") or DEFAULT_COLLECTION
    chunk_size = int(job.get("chunk_size") or DEFAULT_CHUNK_SIZE)
    overlap = float(job.get("overlap") if job.get("overlap") is not None else DEFAULT_OVERLAP)
    path = job["path"]
    filename = job.get("filename") or os.path.basename(path)
    t0 = time.perf_counter()
    update_job(job_id, status="processing", worker=WORKER_ID, started_at=time.time())
    log(logger, logging.INFO, "job started", job_id=job_id, file=filename, collection=collection,
        chunk_size=chunk_size, overlap=overlap)

    with open(path, "rb") as fh:
        data = fh.read()
    sha = hashlib.sha256(data).hexdigest()
    doc_id = sha[:16]

    # --- duplicate prevention (Redis fast path + Qdrant source of truth + lock) ---
    lock_key = f"ingest:lock:{collection}:{sha}"
    if r.exists(doc_key(collection, sha)) or not r.set(lock_key, WORKER_ID, nx=True, ex=900):
        DOCS.labels("duplicate").inc()
        update_job(job_id, status="duplicate", doc_id=doc_id, finished_at=time.time())
        log(logger, logging.INFO, "duplicate document skipped", file=filename, doc_id=doc_id)
        return
    try:
        if pool.call(lambda c: c.collection_exists(collection)):
            existing = pool.call(lambda c: c.count(collection, count_filter=models.Filter(must=[
                models.FieldCondition(key="doc_hash", match=models.MatchValue(value=sha))]), exact=True)).count
            if existing:
                r.set(doc_key(collection, sha), filename)
                DOCS.labels("duplicate").inc()
                update_job(job_id, status="duplicate", doc_id=doc_id, finished_at=time.time())
                log(logger, logging.INFO, "duplicate document skipped (already in qdrant)", file=filename,
                    doc_id=doc_id, points=existing)
                return

        ts = time.perf_counter()
        pages, stats = parse_pdf(data)
        STAGE.labels("parse").observe(time.perf_counter() - ts)
        OCR_PAGES.inc(stats["ocr_pages"])

        title, product = doc_title(filename)
        chunks = chunk_pages(pages, encoder, chunk_size=chunk_size, overlap=overlap)
        if not chunks:
            raise InvalidDocument("no chunks produced")
        # contextual header: helps the embedding know which policy a chunk is from
        embed_texts = [f"{title} | {c.section}\n{c.text}" for c in chunks]

        ts = time.perf_counter()
        dense, sparse = embed(embed_texts)
        STAGE.labels("embed").observe(time.perf_counter() - ts)
        dim = len(dense[0])

        ts = time.perf_counter()
        pool.call(lambda c: ensure_collection(c, collection, dim))
        now = time.time()
        points = []
        for c, vec, i in zip(chunks, dense, range(len(chunks))):
            vector = {"dense": vec}
            if sparse is not None:
                vector["sparse"] = models.SparseVector(**sparse[i])
            points.append(models.PointStruct(
                id=str(uuid.uuid5(POINT_NS, f"{sha}:{chunk_size}:{overlap}:{c.index}")),
                vector=vector,
                payload={"doc_id": doc_id, "doc_hash": sha, "doc_name": title, "file_name": filename,
                         "product": product, "page": c.page, "pages": c.pages, "section": c.section,
                         "chunk_index": c.index, "n_tokens": c.n_tokens, "chunk_size": chunk_size,
                         "overlap": overlap, "text": c.text, "ingested_at": now}))
        for i in range(0, len(points), UPSERT_BATCH):
            batch = points[i:i + UPSERT_BATCH]
            pool.call(lambda cl, b=batch: cl.upsert(collection, points=b, wait=True))
        STAGE.labels("upsert").observe(time.perf_counter() - ts)

        # --- versioning: a changed file with the same name replaces the old version ---
        old = models.Filter(must=[models.FieldCondition(key="file_name", match=models.MatchValue(value=filename))],
                            must_not=[models.FieldCondition(key="doc_hash", match=models.MatchValue(value=sha))])
        pool.call(lambda c: c.delete(collection, points_selector=models.FilterSelector(filter=old), wait=True))
        version = r.incr(f"ingest:version:{collection}:{filename}")

        r.set(doc_key(collection, sha), filename)
        elapsed = time.perf_counter() - t0
        CHUNKS.inc(len(points))
        DOCS.labels("indexed").inc()
        DURATION.observe(elapsed)
        update_job(job_id, status="done", doc_id=doc_id, chunks=len(points), pages=stats["page_count"],
                   ocr_pages=stats["ocr_pages"], version=version, duration_s=round(elapsed, 2), finished_at=time.time())
        log(logger, logging.INFO, "document indexed", file=filename, doc_id=doc_id, chunks=len(points),
            pages=stats["page_count"], ocr_pages=stats["ocr_pages"], version=version,
            duration_s=round(elapsed, 2), chunks_per_s=round(len(points) / max(elapsed, 1e-6), 2))
    finally:
        r.delete(lock_key)


def main() -> None:
    start_http_server(METRICS_PORT)
    log(logger, logging.INFO, "worker started", worker=WORKER_ID)
    while _running:
        try:
            QUEUE_LEN.set(r.llen(QUEUE))
            raw = r.blmove(QUEUE, PROCESSING, timeout=2, src="RIGHT", dest="LEFT")
        except redis.RedisError as exc:
            log(logger, logging.ERROR, "redis unavailable", error=str(exc))
            time.sleep(2)
            continue
        if raw is None:
            continue
        job = json.loads(raw)
        BUSY.set(1)
        try:
            process(job)
        except InvalidDocument as exc:
            FAILURES.labels("invalid_document").inc()
            DOCS.labels("failed").inc()
            update_job(job["job_id"], status="failed", error=str(exc), finished_at=time.time())
            r.lpush(FAILED, raw)
            log(logger, logging.ERROR, "ingestion failed: invalid document", file=job.get("filename"), error=str(exc))
        except Exception as exc:  # never crash the worker on one bad job
            reason = type(exc).__name__
            FAILURES.labels(reason).inc()
            DOCS.labels("failed").inc()
            update_job(job["job_id"], status="failed", error=f"{reason}: {str(exc)[:300]}", finished_at=time.time())
            r.lpush(FAILED, raw)
            log(logger, logging.ERROR, "ingestion failed", file=job.get("filename"), error=str(exc)[:300], exc_info=True)
        finally:
            BUSY.set(0)
            r.lrem(PROCESSING, 1, raw)
            request_id_var.set("-")
    log(logger, logging.INFO, "worker stopped")


if __name__ == "__main__":
    main()
