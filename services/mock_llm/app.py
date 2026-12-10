"""Simulated OpenAI-compatible LLM endpoint for INFRASTRUCTURE testing only.

Lets load tests measure the system without external rate limits / cost, and
lets fault tests simulate an unavailable LLM (POST /admin/config fail_rate=1).
Results obtained with it are reported separately from real RAG results."""
from __future__ import annotations

import asyncio
import os
import random
import re
import time
import uuid

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from rag_common.logging_setup import setup_logging
from rag_common.web import instrument

logger = setup_logging()
app = FastAPI(title="Mock LLM (simulated)", version="1.0.0")
instrument(app, logger)

CFG = {
    "latency_min_ms": int(os.getenv("MOCK_LATENCY_MIN_MS", "400")),
    "latency_max_ms": int(os.getenv("MOCK_LATENCY_MAX_MS", "1200")),
    "fail_rate": float(os.getenv("MOCK_FAIL_RATE", "0")),
    "fail_status": 503,
}


class ConfigUpdate(BaseModel):
    latency_min_ms: int | None = None
    latency_max_ms: int | None = None
    fail_rate: float | None = None
    fail_status: int | None = None


@app.post("/admin/config")
def update_config(cfg: ConfigUpdate) -> dict:
    CFG.update({k: v for k, v in cfg.model_dump().items() if v is not None})
    return CFG


@app.get("/admin/config")
def get_config() -> dict:
    return CFG


@app.post("/v1/chat/completions")
async def chat(body: dict):
    await asyncio.sleep(random.uniform(CFG["latency_min_ms"], CFG["latency_max_ms"]) / 1000)
    if random.random() < CFG["fail_rate"]:
        return JSONResponse({"error": {"message": "simulated upstream failure"}}, status_code=CFG["fail_status"])
    user = next((m["content"] for m in reversed(body.get("messages", [])) if m.get("role") == "user"), "")
    m = re.search(r"\[1\][^\n]*\n(.+?)(?:\n\n\[2\]|\n\nQuestion:)", user, re.S)
    if m:
        answer = f"According to the policy wording, {m.group(1).strip()[:300]} [1]"
    else:
        answer = "I don't have enough information in the provided policy documents to answer this question."
    p_tok = max(1, len(user) // 4)
    c_tok = max(1, len(answer) // 4)
    return {
        "id": f"mock-{uuid.uuid4().hex[:12]}", "object": "chat.completion", "created": int(time.time()),
        "model": body.get("model", "mock"),
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": answer}}],
        "usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": p_tok + c_tok},
    }
