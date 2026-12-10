"""Resilient service-to-service HTTP: timeouts, bounded retries with
exponential backoff + jitter, and X-Request-ID propagation."""
from __future__ import annotations

import asyncio
import logging
import random

import httpx
from prometheus_client import Counter

from .logging_setup import SERVICE_NAME, log, request_id_var

RETRYABLE_STATUS = {502, 503, 504}

UPSTREAM_RETRIES = Counter("upstream_retries_total", "Retried upstream calls", ["service", "target"])
UPSTREAM_FAILURES = Counter("upstream_failures_total", "Upstream calls that failed after retries", ["service", "target"])

logger = logging.getLogger("rag_common.http")


class UpstreamError(Exception):
    def __init__(self, target: str, detail: str, status: int | None = None):
        super().__init__(f"{target}: {detail}")
        self.target = target
        self.detail = detail
        self.status = status


async def post_json(
    client: httpx.AsyncClient,
    url: str,
    payload: dict,
    *,
    target: str,
    retries: int = 2,
    backoff: float = 0.25,
    timeout: float = 10.0,
) -> dict:
    """POST JSON; retry transport errors / 502-504 up to `retries` times."""
    headers = {"X-Request-ID": request_id_var.get()}
    last_detail = ""
    last_status = None
    for attempt in range(retries + 1):
        try:
            resp = await client.post(url, json=payload, headers=headers, timeout=timeout)
            if resp.status_code in RETRYABLE_STATUS:
                last_status = resp.status_code
                last_detail = f"HTTP {resp.status_code}: {resp.text[:200]}"
            elif resp.status_code >= 400:
                raise UpstreamError(target, f"HTTP {resp.status_code}: {resp.text[:300]}", resp.status_code)
            else:
                return resp.json()
        except httpx.TransportError as exc:  # connect errors, timeouts, resets
            last_detail = f"{type(exc).__name__}: {exc}"
            last_status = None
        if attempt < retries:
            UPSTREAM_RETRIES.labels(SERVICE_NAME, target).inc()
            delay = backoff * (2**attempt) + random.uniform(0, backoff)
            log(logger, logging.WARNING, "upstream retry", target=target, attempt=attempt + 1, error=last_detail)
            await asyncio.sleep(delay)
    UPSTREAM_FAILURES.labels(SERVICE_NAME, target).inc()
    raise UpstreamError(target, last_detail, last_status)
