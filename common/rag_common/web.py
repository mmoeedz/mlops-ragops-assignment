"""FastAPI helpers: request-id + metrics middleware, /metrics and /health."""
from __future__ import annotations

import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

from .logging_setup import SERVICE_NAME, log, request_id_var

LATENCY_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 3, 5, 7.5, 10, 15, 20, 30, 60)

HTTP_REQUESTS = Counter(
    "http_requests_total", "HTTP requests processed", ["service", "method", "route", "status"]
)
HTTP_LATENCY = Histogram(
    "http_request_duration_seconds", "HTTP request latency", ["service", "route"], buckets=LATENCY_BUCKETS
)

_SKIP_LOG = {"/metrics", "/health", "/ready"}


def instrument(app: FastAPI, logger: logging.Logger) -> None:
    @app.middleware("http")
    async def _mw(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        token = request_id_var.set(rid)
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:  # unhandled -> 500 JSON, never crash the worker
            log(logger, logging.ERROR, "unhandled error", path=request.url.path, exc_info=True)
            response = JSONResponse({"error": "internal_error", "request_id": rid}, status_code=500)
        finally:
            elapsed = time.perf_counter() - start
            route = request.scope.get("route")
            route_path = getattr(route, "path", "unmatched")
            HTTP_REQUESTS.labels(SERVICE_NAME, request.method, route_path, str(status)).inc()
            HTTP_LATENCY.labels(SERVICE_NAME, route_path).observe(elapsed)
            if route_path not in _SKIP_LOG:
                log(
                    logger,
                    logging.INFO if status < 500 else logging.ERROR,
                    "request completed",
                    method=request.method,
                    path=route_path,
                    status=status,
                    duration_ms=round(elapsed * 1000, 2),
                )
            request_id_var.reset(token)
        response.headers["X-Request-ID"] = rid
        return response

    @app.get("/metrics", include_in_schema=False)
    def metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.get("/health", tags=["ops"])
    def health() -> dict:
        return {"status": "ok", "service": SERVICE_NAME}
