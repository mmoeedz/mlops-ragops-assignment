"""Retrieval service: query -> embedding (via embedding service, cached in
Redis) -> Qdrant search (dense, or hybrid dense+BM25 with RRF fusion).
Stateless -> scale with replicas. Qdrant access fails over across nodes."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from contextlib import asynccontextmanager

import httpx
import redis.asyncio as aioredis
from fastapi import FastAPI, HTTPException
from prometheus_client import Counter, Gauge, Histogram
from pydantic import BaseModel, Field
from qdrant_client import models

from rag_common.http import UpstreamError, post_json
from rag_common.logging_setup import log, setup_logging
from rag_common.qdrant_pool import QdrantPool
from rag_common.web import LATENCY_BUCKETS, instrument

logger = setup_logging()

EMBEDDING_URL = os.getenv("EMBEDDING_URL", "http://lb:8081")
DEFAULT_COLLECTION = os.getenv("QDRANT_COLLECTION", "policies")
DEFAULT_TOP_K = int(os.getenv("TOP_K", "5"))
DEFAULT_HYBRID = os.getenv("HYBRID_SEARCH", "true").lower() == "true"
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
EMB_CACHE_TTL = int(os.getenv("EMBED_CACHE_TTL", "86400"))

STAGE_LATENCY = Histogram("retrieval_stage_latency_seconds", "Retrieval stage latency", ["stage"], buckets=LATENCY_BUCKETS)
TOP_SCORE = Histogram("retrieval_top_score", "Best dense similarity per query",
                      buckets=(0.1, 0.2, 0.3, 0.4, 0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 0.85, 0.9, 1.0))
RESULTS = Histogram("retrieval_results_count", "Chunks returned per query", buckets=(0, 1, 2, 3, 5, 10, 20))
CACHE = Counter("embedding_cache_total", "Query-embedding cache lookups", ["result"])
POINTS = Gauge("qdrant_collection_points", "Points in a Qdrant collection", ["collection"])
INDEXED = Gauge("qdrant_collection_indexed_vectors", "Indexed vectors in a Qdrant collection", ["collection"])
SEGMENTS = Gauge("qdrant_collection_segments", "Segments in a Qdrant collection", ["collection"])

pool = QdrantPool()
state: dict = {}


async def _collection_stats_loop():
    """Export Qdrant collection statistics as Prometheus gauges."""
    while True:
        try:
            cols = await asyncio.to_thread(pool.call, lambda c: c.get_collections())
            for col in cols.collections:
                info = await asyncio.to_thread(pool.call, lambda c, n=col.name: c.get_collection(n))
                POINTS.labels(col.name).set(info.points_count or 0)
                INDEXED.labels(col.name).set(info.indexed_vectors_count or 0)
                SEGMENTS.labels(col.name).set(info.segments_count or 0)
        except Exception as exc:
            log(logger, logging.WARNING, "collection stats failed", error=str(exc)[:200])
        await asyncio.sleep(15)


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["http"] = httpx.AsyncClient(limits=httpx.Limits(max_connections=200, max_keepalive_connections=50))
    state["redis"] = aioredis.from_url(REDIS_URL, socket_timeout=1, socket_connect_timeout=1)
    task = asyncio.create_task(_collection_stats_loop())
    yield
    task.cancel()
    await state["http"].aclose()
    await state["redis"].aclose()


app = FastAPI(title="Retrieval Service", version="1.0.0", lifespan=lifespan)
instrument(app, logger)


class RetrieveRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    top_k: int = Field(DEFAULT_TOP_K, ge=1, le=50)
    collection: str | None = None
    hybrid: bool | None = None


class Chunk(BaseModel):
    id: str
    score: float
    text: str
    doc_id: str
    doc_name: str
    page: int | None = None
    pages: list[int] | None = None
    section: str | None = None


class RetrieveResponse(BaseModel):
    chunks: list[Chunk]
    top_dense_score: float
    collection: str
    hybrid: bool
    timings: dict


async def _query_embedding(query: str, hybrid: bool) -> dict:
    key = "emb:" + hashlib.sha256(f"{hybrid}|{query}".encode()).hexdigest()
    r = state["redis"]
    try:
        cached = await r.get(key)
        if cached:
            CACHE.labels("hit").inc()
            return json.loads(cached)
    except Exception:
        CACHE.labels("error").inc()
    CACHE.labels("miss").inc()
    data = await post_json(state["http"], f"{EMBEDDING_URL}/embed",
                           {"texts": [query], "kind": "query", "sparse": hybrid},
                           target="embedding", retries=2, timeout=10)
    out = {"dense": data["dense"][0], "sparse": (data.get("sparse") or [None])[0]}
    try:
        await r.set(key, json.dumps(out), ex=EMB_CACHE_TTL)
    except Exception:
        pass
    return out


def _to_chunk(p) -> Chunk:
    pl = p.payload or {}
    return Chunk(id=str(p.id), score=float(p.score), text=pl.get("text", ""), doc_id=pl.get("doc_id", ""),
                 doc_name=pl.get("doc_name", ""), page=pl.get("page"), pages=pl.get("pages"),
                 section=pl.get("section"))


@app.get("/ready", tags=["ops"])
async def ready() -> dict:
    try:
        await asyncio.to_thread(pool.call, lambda c: c.get_collections())
    except Exception as exc:
        raise HTTPException(503, f"qdrant unavailable: {exc}") from exc
    return {"status": "ready"}


@app.post("/retrieve", response_model=RetrieveResponse, tags=["retrieval"])
async def retrieve(req: RetrieveRequest) -> RetrieveResponse:
    collection = req.collection or DEFAULT_COLLECTION
    hybrid = DEFAULT_HYBRID if req.hybrid is None else req.hybrid
    t0 = time.perf_counter()
    try:
        emb = await _query_embedding(req.query, hybrid)
    except UpstreamError as exc:
        raise HTTPException(503, f"embedding unavailable: {exc.detail}") from exc
    t_embed = time.perf_counter() - t0
    STAGE_LATENCY.labels("embed").observe(t_embed)

    dense_req = models.QueryRequest(query=emb["dense"], using="dense", limit=req.top_k, with_payload=True)
    requests = [dense_req]
    if hybrid and emb["sparse"]:
        prefetch_k = max(req.top_k * 4, 20)
        requests.append(models.QueryRequest(
            prefetch=[
                models.Prefetch(query=emb["dense"], using="dense", limit=prefetch_k),
                models.Prefetch(query=models.SparseVector(**emb["sparse"]), using="sparse", limit=prefetch_k),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            limit=req.top_k,
            with_payload=True,
        ))
    t1 = time.perf_counter()
    try:
        results = await asyncio.to_thread(pool.call, lambda c: c.query_batch_points(collection, requests=requests))
    except Exception as exc:
        if "Not found" in str(exc) or "doesn't exist" in str(exc):
            log(logger, logging.WARNING, "collection missing", collection=collection)
            return RetrieveResponse(chunks=[], top_dense_score=0.0, collection=collection, hybrid=hybrid,
                                    timings={"embed_s": t_embed, "search_s": 0.0})
        raise HTTPException(503, f"qdrant unavailable: {str(exc)[:200]}") from exc
    t_search = time.perf_counter() - t1
    STAGE_LATENCY.labels("search").observe(t_search)

    dense_points = results[0].points
    top_dense = float(dense_points[0].score) if dense_points else 0.0
    points = results[1].points if len(results) > 1 else dense_points
    chunks = [_to_chunk(p) for p in points]
    TOP_SCORE.observe(top_dense)
    RESULTS.observe(len(chunks))
    total = time.perf_counter() - t0
    STAGE_LATENCY.labels("total").observe(total)
    log(logger, logging.INFO, "retrieved", collection=collection, hybrid=hybrid, top_k=req.top_k,
        top_dense_score=round(top_dense, 4), doc_ids=[c.doc_id for c in chunks],
        chunk_ids=[c.id for c in chunks], embed_ms=round(t_embed * 1000, 1), search_ms=round(t_search * 1000, 1))
    return RetrieveResponse(chunks=chunks, top_dense_score=top_dense, collection=collection, hybrid=hybrid,
                            timings={"embed_s": round(t_embed, 4), "search_s": round(t_search, 4)})
