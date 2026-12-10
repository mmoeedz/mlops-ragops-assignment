"""Ingestion API: accepts uploads / directory scans and enqueues jobs for the
worker pool. Returns immediately (202) so ingestion never blocks queries."""
from __future__ import annotations

import glob
import json
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager

import redis
from fastapi import FastAPI, File, HTTPException, UploadFile
from prometheus_client import Counter, Gauge
from pydantic import BaseModel, Field

from common_ingest import (DEFAULT_COLLECTION, FAILED, JOBS_INDEX, PROCESSING, QUEUE, job_key)
from rag_common.logging_setup import log, setup_logging
from rag_common.web import instrument

logger = setup_logging()

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
RAW_DIR = os.getenv("RAW_DIR", "/data/raw")
INCOMING_DIR = os.getenv("INCOMING_DIR", "/data/incoming")
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "50"))
AUTO_INGEST = os.getenv("AUTO_INGEST", "true").lower() == "true"

ENQUEUED = Counter("ingestion_jobs_enqueued_total", "Ingestion jobs enqueued", ["source"])
QUEUE_LEN = Gauge("ingestion_queue_length_api", "Jobs waiting (seen by API)")
FAILED_LEN = Gauge("ingestion_failed_jobs", "Jobs in the failed list")

r = redis.Redis.from_url(REDIS_URL, decode_responses=True)


def enqueue(path: str, filename: str, source: str, collection: str | None = None,
            chunk_size: int | None = None, overlap: float | None = None) -> str:
    job_id = uuid.uuid4().hex
    job = {"job_id": job_id, "path": path, "filename": filename, "collection": collection or DEFAULT_COLLECTION,
           "chunk_size": chunk_size, "overlap": overlap, "enqueued_at": time.time()}
    r.hset(job_key(job_id), mapping={"status": "queued", "filename": filename,
                                     "collection": job["collection"], "enqueued_at": str(job["enqueued_at"])})
    r.expire(job_key(job_id), 7 * 86400)
    r.lpush(QUEUE, json.dumps(job))
    r.lpush(JOBS_INDEX, job_id)
    r.ltrim(JOBS_INDEX, 0, 999)
    ENQUEUED.labels(source).inc()
    log(logger, logging.INFO, "job enqueued", job_id=job_id, file=filename, collection=job["collection"], source=source)
    return job_id


def scan(directory: str, collection=None, chunk_size=None, overlap=None) -> list[dict]:
    files = sorted(glob.glob(os.path.join(directory, "*.pdf")) + glob.glob(os.path.join(directory, "*.PDF")))
    return [{"file": os.path.basename(f), "job_id": enqueue(f, os.path.basename(f), "scan", collection, chunk_size, overlap)}
            for f in files]


@asynccontextmanager
async def lifespan(_: FastAPI):
    os.makedirs(INCOMING_DIR, exist_ok=True)
    if AUTO_INGEST:
        # only one API replica performs the startup scan; duplicates are skipped by workers anyway
        if r.set("ingest:autoscan", "1", nx=True, ex=60):
            jobs = scan(RAW_DIR)
            log(logger, logging.INFO, "auto-ingest scan enqueued", files=len(jobs))
    yield


app = FastAPI(title="Ingestion API", version="1.0.0", lifespan=lifespan)
instrument(app, logger)


class ScanRequest(BaseModel):
    directory: str = Field(RAW_DIR, description="Directory (inside the container) with PDFs")
    collection: str | None = None
    chunk_size: int | None = Field(None, ge=32, le=4096)
    overlap: float | None = Field(None, ge=0, lt=1)


@app.get("/ready", tags=["ops"])
def ready() -> dict:
    try:
        r.ping()
    except redis.RedisError as exc:
        raise HTTPException(503, f"redis unavailable: {exc}") from exc
    return {"status": "ready"}


@app.post("/documents", status_code=202, tags=["ingestion"])
async def upload(file: UploadFile = File(...), collection: str | None = None) -> dict:
    """Upload one PDF; it is validated and indexed asynchronously by the worker pool."""
    name = os.path.basename(file.filename or "upload.pdf")
    data = await file.read()
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"file larger than {MAX_UPLOAD_MB} MB")
    if not data:
        raise HTTPException(400, "empty file")
    path = os.path.join(INCOMING_DIR, f"{uuid.uuid4().hex[:12]}_{name}")
    with open(path, "wb") as fh:
        fh.write(data)
    # The file name of the upload (not the temp prefix) identifies document versions.
    job_id = enqueue(path, name, "upload", collection)
    return {"job_id": job_id, "status": "queued", "file": name}


@app.post("/scan", status_code=202, tags=["ingestion"])
def scan_dir(req: ScanRequest) -> dict:
    """Enqueue every PDF in a directory (optionally into an experiment collection)."""
    if not os.path.isdir(req.directory):
        raise HTTPException(404, "directory not found")
    jobs = scan(req.directory, req.collection, req.chunk_size, req.overlap)
    return {"enqueued": len(jobs), "jobs": jobs}


@app.get("/jobs/{job_id}", tags=["ingestion"])
def job_status(job_id: str) -> dict:
    data = r.hgetall(job_key(job_id))
    if not data:
        raise HTTPException(404, "job not found")
    return {"job_id": job_id, **data}


@app.get("/jobs", tags=["ingestion"])
def list_jobs(limit: int = 50) -> list[dict]:
    ids = r.lrange(JOBS_INDEX, 0, max(0, min(limit, 1000) - 1))
    return [{"job_id": j, **r.hgetall(job_key(j))} for j in ids]


@app.get("/stats", tags=["ingestion"])
def stats() -> dict:
    q, p, f = r.llen(QUEUE), r.llen(PROCESSING), r.llen(FAILED)
    QUEUE_LEN.set(q)
    FAILED_LEN.set(f)
    return {"queued": q, "processing": p, "failed": f}
