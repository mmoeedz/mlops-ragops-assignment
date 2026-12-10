"""Generation service: builds a grounded prompt from retrieved chunks and calls
an OpenAI-compatible LLM API (DeepSeek by default). Bounded retries with
exponential backoff, timeouts, token + cost accounting, graceful 503 on
LLM failure. Stateless -> scale with replicas."""
from __future__ import annotations

import asyncio
import logging
import os
import random
import re
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from prometheus_client import Counter, Histogram
from pydantic import BaseModel, Field

from rag_common.logging_setup import log, setup_logging
from rag_common.web import LATENCY_BUCKETS, instrument

logger = setup_logging()


def _read_secret() -> str:
    """API key from a Docker secret file if provided, else from env. Never logged."""
    path = os.getenv("LLM_API_KEY_FILE")
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            return fh.read().strip()
    return os.getenv("LLM_API_KEY", "").strip()


LLM_BASE_URL = os.getenv("LLM_BASE_URL", "https://api.deepseek.com/v1").rstrip("/")
LLM_MODEL = os.getenv("LLM_MODEL", "deepseek-chat")
LLM_API_KEY = _read_secret()
LLM_TIMEOUT = float(os.getenv("LLM_TIMEOUT", "45"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "600"))
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0"))
# USD per 1M tokens -- set to the provider's current price list.
PRICE_IN = float(os.getenv("LLM_PRICE_INPUT_PER_M", "0.28"))
PRICE_OUT = float(os.getenv("LLM_PRICE_OUTPUT_PER_M", "0.42"))
MAX_CONTEXT_CHARS = int(os.getenv("MAX_CONTEXT_CHARS", "16000"))

ABSTAIN_TEXT = "I don't have enough information in the provided policy documents to answer this question."

SYSTEM_PROMPT = f"""You are an insurance policy assistant answering questions about UBL Insurers policy wordings.
Rules:
1. Use ONLY the numbered context passages. Never use outside knowledge.
2. Cite every claim with the passage number in square brackets, e.g. [1] or [2][3].
3. If the passages do not contain enough information to answer, or the question is not about these
   insurance policies, reply with exactly: "{ABSTAIN_TEXT}"
4. Be concise and precise. State conditions, limits and exclusions exactly as written in the policy."""

LLM_LATENCY = Histogram("llm_request_latency_seconds", "LLM API latency (successful call)", ["model"], buckets=LATENCY_BUCKETS)
LLM_TOKENS = Counter("llm_tokens_total", "LLM tokens consumed", ["model", "type"])
LLM_COST = Counter("llm_cost_usd_total", "Estimated LLM cost in USD", ["model"])
LLM_ERRORS = Counter("llm_errors_total", "LLM API errors", ["model", "reason"])
LLM_RETRIES = Counter("llm_retries_total", "LLM API retries", ["model"])
LLM_ABSTAIN = Counter("llm_abstentions_total", "Answers where the LLM abstained", ["model"])

state: dict = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    state["http"] = httpx.AsyncClient(limits=httpx.Limits(max_connections=200, max_keepalive_connections=50))
    if not LLM_API_KEY:
        log(logger, logging.WARNING, "LLM_API_KEY not set; only keyless endpoints (mock LLM) will work",
            base_url=LLM_BASE_URL)
    log(logger, logging.INFO, "generation ready", base_url=LLM_BASE_URL, model=LLM_MODEL,
        max_retries=LLM_MAX_RETRIES, timeout_s=LLM_TIMEOUT)
    yield
    await state["http"].aclose()


app = FastAPI(title="Generation Service", version="1.0.0", lifespan=lifespan)
instrument(app, logger)


class Context(BaseModel):
    text: str
    doc_name: str = ""
    page: int | None = None
    section: str | None = None


class GenerateRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=2000)
    contexts: list[Context] = Field(default_factory=list)


class GenerateResponse(BaseModel):
    answer: str
    abstained: bool
    citations: list[int]
    model: str
    usage: dict
    cost_usd: float
    llm_latency_s: float
    attempts: int


def build_prompt(question: str, contexts: list[Context]) -> str:
    parts, used = [], 0
    for i, c in enumerate(contexts, start=1):
        header = f"[{i}] Source: {c.doc_name}"
        if c.page:
            header += f", page {c.page}"
        if c.section:
            header += f", section: {c.section}"
        block = f"{header}\n{c.text.strip()}"
        if used + len(block) > MAX_CONTEXT_CHARS:
            break
        parts.append(block)
        used += len(block)
    ctx = "\n\n".join(parts) if parts else "(no relevant passages were found)"
    return f"Context passages:\n\n{ctx}\n\nQuestion: {question}\n\nAnswer (with citations):"


def is_abstention(answer: str) -> bool:
    a = answer.lower()
    return "don't have enough information" in a or "do not have enough information" in a


async def call_llm(messages: list[dict]) -> tuple[dict, int, float]:
    headers = {"Content-Type": "application/json"}
    if LLM_API_KEY:
        headers["Authorization"] = f"Bearer {LLM_API_KEY}"
    body = {"model": LLM_MODEL, "messages": messages, "temperature": LLM_TEMPERATURE, "max_tokens": LLM_MAX_TOKENS}
    last_err = "unknown"
    for attempt in range(1, LLM_MAX_RETRIES + 2):  # 1 try + LLM_MAX_RETRIES retries
        start = time.perf_counter()
        retry_after = None
        try:
            resp = await state["http"].post(f"{LLM_BASE_URL}/chat/completions", json=body, headers=headers,
                                            timeout=LLM_TIMEOUT)
            if resp.status_code == 200:
                elapsed = time.perf_counter() - start
                LLM_LATENCY.labels(LLM_MODEL).observe(elapsed)
                return resp.json(), attempt, elapsed
            reason = "rate_limited" if resp.status_code == 429 else f"http_{resp.status_code}"
            last_err = f"{reason}: {resp.text[:200]}"
            LLM_ERRORS.labels(LLM_MODEL, reason).inc()
            if resp.status_code in (400, 401, 403, 404, 422):  # not retryable
                break
            ra = resp.headers.get("retry-after")
            retry_after = float(ra) if ra and ra.replace(".", "", 1).isdigit() else None
        except httpx.TimeoutException:
            last_err = "timeout"
            LLM_ERRORS.labels(LLM_MODEL, "timeout").inc()
        except httpx.TransportError as exc:
            last_err = f"connection: {type(exc).__name__}"
            LLM_ERRORS.labels(LLM_MODEL, "connection").inc()
        if attempt <= LLM_MAX_RETRIES:
            LLM_RETRIES.labels(LLM_MODEL).inc()
            delay = min(retry_after if retry_after is not None else 0.5 * 2 ** (attempt - 1) + random.uniform(0, 0.3), 8)
            log(logger, logging.WARNING, "llm call failed, retrying", attempt=attempt, error=last_err, delay_s=round(delay, 2))
            await asyncio.sleep(delay)
    log(logger, logging.ERROR, "llm api failure", error=last_err, attempts=attempt, model=LLM_MODEL)
    raise HTTPException(503, {"error": "llm_unavailable", "detail": last_err, "attempts": attempt})


@app.post("/generate", response_model=GenerateResponse, tags=["generation"])
async def generate(req: GenerateRequest) -> GenerateResponse:
    messages = [{"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": build_prompt(req.question, req.contexts)}]
    data, attempts, elapsed = await call_llm(messages)
    answer = (data.get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
    usage = data.get("usage") or {}
    p_tok, c_tok = int(usage.get("prompt_tokens", 0)), int(usage.get("completion_tokens", 0))
    cost = p_tok / 1e6 * PRICE_IN + c_tok / 1e6 * PRICE_OUT
    LLM_TOKENS.labels(LLM_MODEL, "input").inc(p_tok)
    LLM_TOKENS.labels(LLM_MODEL, "output").inc(c_tok)
    LLM_COST.labels(LLM_MODEL).inc(cost)
    abstained = is_abstention(answer)
    if abstained:
        LLM_ABSTAIN.labels(LLM_MODEL).inc()
    n = len(req.contexts)
    citations = sorted({int(m) for m in re.findall(r"\[(\d+)\]", answer) if 1 <= int(m) <= n})
    log(logger, logging.INFO, "generated", model=LLM_MODEL, prompt_tokens=p_tok, completion_tokens=c_tok,
        cost_usd=round(cost, 6), llm_ms=round(elapsed * 1000, 1), attempts=attempts, abstained=abstained,
        citations=citations)
    return GenerateResponse(answer=answer, abstained=abstained, citations=citations, model=LLM_MODEL,
                            usage={"prompt_tokens": p_tok, "completion_tokens": c_tok}, cost_usd=round(cost, 8),
                            llm_latency_s=round(elapsed, 4), attempts=attempts)


@app.get("/ready", tags=["ops"])
def ready() -> dict:
    return {"status": "ready", "model": LLM_MODEL, "key_configured": bool(LLM_API_KEY)}
