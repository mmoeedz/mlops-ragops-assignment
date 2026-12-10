"""API gateway / RAG orchestrator (online pipeline entry point).

POST /query: retrieval -> abstention check -> generation -> answer + sources.
Adds Redis answer caching, admission control (backpressure -> HTTP 429),
per-stage latency metrics and structured logs with request ids.
Stateless -> runs as N replicas behind the nginx load balancer."""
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
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Gauge, Histogram
from pydantic import BaseModel, Field

from rag_common.http import UpstreamError, post_json
from rag_common.logging_setup import log, request_id_var, setup_logging
from rag_common.web import LATENCY_BUCKETS, instrument

logger = setup_logging()

RETRIEVAL_URL = os.getenv("RETRIEVAL_URL", "http://lb:8082")
GENERATION_URL = os.getenv("GENERATION_URL", "http://lb:8083")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
ABSTAIN_THRESHOLD = float(os.getenv("ABSTAIN_SCORE_THRESHOLD", "0.55"))
CACHE_TTL = int(os.getenv("ANSWER_CACHE_TTL", "3600"))
CACHE_ENABLED = os.getenv("ANSWER_CACHE", "true").lower() == "true"
MAX_INFLIGHT = int(os.getenv("MAX_INFLIGHT", "64"))
QUEUE_TIMEOUT = float(os.getenv("QUEUE_TIMEOUT_S", "5"))
RETRIEVAL_TIMEOUT = float(os.getenv("RETRIEVAL_TIMEOUT_S", "15"))
GENERATION_TIMEOUT = float(os.getenv("GENERATION_TIMEOUT_S", "120"))
ABSTAIN_TEXT = "I don't have enough information in the provided policy documents to answer this question."

E2E = Histogram("rag_e2e_latency_seconds", "End-to-end /query latency", ["outcome"], buckets=LATENCY_BUCKETS)
STAGE = Histogram("rag_stage_latency_seconds", "Per-stage latency seen by the gateway", ["stage"], buckets=LATENCY_BUCKETS)
REQUESTS = Counter("rag_requests_total", "RAG queries by outcome", ["outcome"])
CACHE = Counter("rag_answer_cache_total", "Answer cache lookups", ["result"])
INFLIGHT = Gauge("rag_inflight_requests", "Queries currently being processed")
ABSTAIN = Counter("rag_abstentions_total", "Abstentions by reason", ["reason"])

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["http"] = httpx.AsyncClient(limits=httpx.Limits(max_connections=400, max_keepalive_connections=100))
    state["redis"] = aioredis.from_url(REDIS_URL, socket_timeout=1, socket_connect_timeout=1)
    state["sem"] = asyncio.Semaphore(MAX_INFLIGHT)
    yield
    await state["http"].aclose()
    await state["redis"].aclose()


app = FastAPI(
    title="Insurance Policy RAG API",
    version="1.0.0",
    description="Question answering over UBL Insurers policy wordings with source citations.",
    lifespan=lifespan,
)
instrument(app, logger)


class QueryRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000, examples=["Does motor insurance cover flood damage?"])
    top_k: int | None = Field(None, ge=1, le=50)
    collection: str | None = Field(None, description="Override Qdrant collection (experiments)")
    hybrid: bool | None = Field(None, description="Dense+BM25 hybrid retrieval (default from config)")
    no_cache: bool = Field(False, description="Bypass the answer cache (load tests / evaluation)")


class Source(BaseModel):
    ref: int
    doc_name: str
    doc_id: str
    page: int | None
    section: str | None
    score: float
    chunk_id: str
    cited: bool
    text: str


class QueryResponse(BaseModel):
    request_id: str
    question: str
    answer: str
    abstained: bool
    abstain_reason: str | None = None
    sources: list[Source]
    top_dense_score: float
    latency: dict
    usage: dict | None = None
    cost_usd: float | None = None
    cached: bool = False


def _cache_key(req: QueryRequest) -> str:
    norm = " ".join(req.question.lower().split())
    raw = json.dumps([norm, req.top_k, req.collection, req.hybrid])
    return "ans:" + hashlib.sha256(raw.encode()).hexdigest()


def _error(status: int, code: str, detail: str) -> JSONResponse:
    return JSONResponse({"error": code, "detail": detail, "request_id": request_id_var.get()}, status_code=status)


@app.get("/ready", tags=["ops"])
async def ready():
    try:
        await state["redis"].ping()
    except Exception:
        return _error(503, "not_ready", "redis unavailable")
    return {"status": "ready"}


@app.post("/query", response_model=QueryResponse, tags=["rag"],
          responses={429: {"description": "Overloaded (backpressure)"}, 503: {"description": "Dependency unavailable"}})
async def query(req: QueryRequest):
    t0 = time.perf_counter()
    sem: asyncio.Semaphore = state["sem"]
    try:
        await asyncio.wait_for(sem.acquire(), timeout=QUEUE_TIMEOUT)
    except asyncio.TimeoutError:
        REQUESTS.labels("rejected").inc()
        log(logger, logging.WARNING, "backpressure: request rejected", inflight=MAX_INFLIGHT)
        return _error(429, "overloaded", "Too many concurrent requests, retry later")
    INFLIGHT.inc()
    try:
        return await _handle(req, t0)
    finally:
        INFLIGHT.dec()
        sem.release()


async def _handle(req: QueryRequest, t0: float):
    rid = request_id_var.get()
    use_cache = CACHE_ENABLED and not req.no_cache
    key = _cache_key(req)
    if use_cache:
        try:
            hit = await state["redis"].get(key)
        except Exception:
            hit = None
            CACHE.labels("error").inc()
        if hit:
            CACHE.labels("hit").inc()
            body = json.loads(hit)
            body.update(request_id=rid, cached=True)
            body["latency"] = {"total_s": round(time.perf_counter() - t0, 4)}
            REQUESTS.labels("cache_hit").inc()
            E2E.labels("cache_hit").observe(time.perf_counter() - t0)
            return body
        CACHE.labels("miss").inc()

    # 1) retrieval
    t1 = time.perf_counter()
    payload = {"query": req.question}
    for f in ("top_k", "collection", "hybrid"):
        if getattr(req, f) is not None:
            payload[f] = getattr(req, f)
    try:
        ret = await post_json(state["http"], f"{RETRIEVAL_URL}/retrieve", payload, target="retrieval",
                              retries=2, timeout=RETRIEVAL_TIMEOUT)
    except UpstreamError as exc:
        REQUESTS.labels("error").inc()
        E2E.labels("error").observe(time.perf_counter() - t0)
        log(logger, logging.ERROR, "retrieval failed", error=exc.detail)
        return _error(503, "retrieval_unavailable", "Document retrieval is temporarily unavailable")
    t_ret = time.perf_counter() - t1
    STAGE.labels("retrieval").observe(t_ret)
    chunks = ret["chunks"]
    top = float(ret.get("top_dense_score", 0.0))
    sources = [Source(ref=i + 1, doc_name=c["doc_name"], doc_id=c["doc_id"], page=c.get("page"),
                      section=c.get("section"), score=round(c["score"], 4), chunk_id=c["id"], cited=False,
                      text=c["text"]) for i, c in enumerate(chunks)]

    # 2) abstain early when retrieval found nothing relevant (saves an LLM call)
    if not chunks or top < ABSTAIN_THRESHOLD:
        reason = "no_results" if not chunks else "low_retrieval_score"
        ABSTAIN.labels(reason).inc()
        REQUESTS.labels("abstained").inc()
        total = time.perf_counter() - t0
        E2E.labels("abstained").observe(total)
        log(logger, logging.INFO, "abstained", reason=reason, top_dense_score=round(top, 4),
            doc_ids=[s.doc_id for s in sources])
        body = QueryResponse(request_id=rid, question=req.question, answer=ABSTAIN_TEXT, abstained=True,
                             abstain_reason=reason, sources=[], top_dense_score=top,
                             latency={"retrieval_s": round(t_ret, 4), "generation_s": 0.0, "total_s": round(total, 4),
                                      **{f"retrieval_{k}": v for k, v in ret.get("timings", {}).items()}})
        await _store(key, body, use_cache)
        return body

    # 3) generation
    t2 = time.perf_counter()
    gen_payload = {"question": req.question,
                   "contexts": [{"text": c["text"], "doc_name": c["doc_name"], "page": c.get("page"),
                                 "section": c.get("section")} for c in chunks]}
    try:
        gen = await post_json(state["http"], f"{GENERATION_URL}/generate", gen_payload, target="generation",
                              retries=1, timeout=GENERATION_TIMEOUT)
    except UpstreamError as exc:
        REQUESTS.labels("error").inc()
        E2E.labels("error").observe(time.perf_counter() - t0)
        log(logger, logging.ERROR, "generation failed", error=exc.detail, doc_ids=[s.doc_id for s in sources])
        return _error(503, "llm_unavailable",
                      "The language model is temporarily unavailable. Please retry shortly.")
    t_gen = time.perf_counter() - t2
    STAGE.labels("generation").observe(t_gen)

    cited = set(gen.get("citations", []))
    for s in sources:
        s.cited = s.ref in cited
    abstained = bool(gen.get("abstained"))
    outcome = "abstained" if abstained else "answered"
    if abstained:
        ABSTAIN.labels("llm").inc()
    REQUESTS.labels(outcome).inc()
    total = time.perf_counter() - t0
    E2E.labels(outcome).observe(total)
    body = QueryResponse(
        request_id=rid, question=req.question, answer=gen["answer"], abstained=abstained,
        abstain_reason="llm" if abstained else None, sources=sources, top_dense_score=top,
        latency={"retrieval_s": round(t_ret, 4), "generation_s": round(t_gen, 4), "llm_s": gen.get("llm_latency_s"),
                 "total_s": round(total, 4), **{f"retrieval_{k}": v for k, v in ret.get("timings", {}).items()}},
        usage=gen.get("usage"), cost_usd=gen.get("cost_usd"))
    log(logger, logging.INFO, "answered", outcome=outcome, doc_ids=[s.doc_id for s in sources],
        cited=sorted(cited), retrieval_ms=round(t_ret * 1000, 1), generation_ms=round(t_gen * 1000, 1),
        total_ms=round(total * 1000, 1), top_dense_score=round(top, 4))
    await _store(key, body, use_cache)
    return body


async def _store(key: str, body: QueryResponse, use_cache: bool) -> None:
    if not use_cache:
        return
    try:
        await state["redis"].set(key, body.model_dump_json(), ex=CACHE_TTL)
    except Exception:
        CACHE.labels("error").inc()
