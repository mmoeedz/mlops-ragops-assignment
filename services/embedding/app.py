"""Embedding service: open-source dense (BAAI/bge-small-en-v1.5) and sparse
(BM25) embeddings via FastEmbed/ONNX. Stateless -> scale with replicas.
The SAME service is used by the offline (ingestion) and online (query)
pipelines so indexing and querying always use identical models."""
from __future__ import annotations

import logging
import os
import time
from typing import Literal

from fastapi import FastAPI
from fastembed import SparseTextEmbedding, TextEmbedding
from prometheus_client import Counter, Histogram
from pydantic import BaseModel, Field

from rag_common.logging_setup import log, setup_logging
from rag_common.web import LATENCY_BUCKETS, instrument

logger = setup_logging()

DENSE_MODEL = os.getenv("EMBED_MODEL", "BAAI/bge-small-en-v1.5")
SPARSE_MODEL = os.getenv("SPARSE_MODEL", "Qdrant/bm25")
CACHE_DIR = os.getenv("FASTEMBED_CACHE", "/models")
THREADS = int(os.getenv("EMBED_THREADS", "2"))

EMBED_LATENCY = Histogram("embedding_latency_seconds", "Embedding compute time", ["kind"], buckets=LATENCY_BUCKETS)
EMBED_TEXTS = Counter("embedding_texts_total", "Texts embedded", ["kind"])
EMBED_BATCH = Histogram("embedding_batch_size", "Texts per embed request", buckets=(1, 2, 4, 8, 16, 32, 64, 128, 256))

t0 = time.perf_counter()
dense = TextEmbedding(DENSE_MODEL, cache_dir=CACHE_DIR, threads=THREADS)
sparse = SparseTextEmbedding(SPARSE_MODEL, cache_dir=CACHE_DIR)
DIM = len(next(iter(dense.embed(["dimension probe"]))))
log(logger, logging.INFO, "models loaded", dense=DENSE_MODEL, sparse=SPARSE_MODEL, dim=DIM,
    load_s=round(time.perf_counter() - t0, 2))

app = FastAPI(title="Embedding Service", version="1.0.0")
instrument(app, logger)


class EmbedRequest(BaseModel):
    texts: list[str] = Field(..., min_length=1, max_length=256)
    kind: Literal["query", "passage"] = "passage"
    sparse: bool = False


class SparseVec(BaseModel):
    indices: list[int]
    values: list[float]


class EmbedResponse(BaseModel):
    model: str
    dim: int
    dense: list[list[float]]
    sparse: list[SparseVec] | None = None


@app.get("/info", tags=["embedding"])
def info() -> dict:
    return {"dense_model": DENSE_MODEL, "sparse_model": SPARSE_MODEL, "dim": DIM}


@app.get("/ready", tags=["ops"])
def ready() -> dict:
    return {"status": "ready", "dim": DIM}


@app.post("/embed", response_model=EmbedResponse, tags=["embedding"])
def embed(req: EmbedRequest) -> EmbedResponse:
    # sync endpoint -> runs in the threadpool; ONNX runtime releases the GIL
    start = time.perf_counter()
    texts = [t if t.strip() else " " for t in req.texts]
    if req.kind == "query":
        vecs = list(dense.query_embed(texts))
    else:
        vecs = list(dense.passage_embed(texts))
    sp = None
    if req.sparse:
        sv = list(sparse.query_embed(texts) if req.kind == "query" else sparse.passage_embed(texts))
        sp = [SparseVec(indices=s.indices.tolist(), values=s.values.tolist()) for s in sv]
    EMBED_LATENCY.labels(req.kind).observe(time.perf_counter() - start)
    EMBED_TEXTS.labels(req.kind).inc(len(texts))
    EMBED_BATCH.observe(len(texts))
    return EmbedResponse(model=DENSE_MODEL, dim=DIM, dense=[v.tolist() for v in vecs], sparse=sp)
