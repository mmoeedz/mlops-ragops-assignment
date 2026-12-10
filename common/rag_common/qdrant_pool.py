"""Fail-over access to a multi-node Qdrant cluster.

Each call is tried against the nodes in rotating order; if a node is down
the next one is used. With replication_factor >= 2 every shard still has a
live replica, so reads keep working while a node is out.
"""
from __future__ import annotations

import itertools
import logging
import os
import threading

from prometheus_client import Counter
from qdrant_client import QdrantClient

from .logging_setup import SERVICE_NAME, log

QDRANT_FAILOVERS = Counter("qdrant_failovers_total", "Qdrant calls that failed over to another node", ["service", "node"])
logger = logging.getLogger("rag_common.qdrant")


def qdrant_urls() -> list[str]:
    raw = os.getenv("QDRANT_URLS", "http://qdrant1:6333")
    return [u.strip() for u in raw.split(",") if u.strip()]


class QdrantPool:
    def __init__(self, urls: list[str] | None = None, timeout: int = 10):
        self.urls = urls or qdrant_urls()
        self.clients = [QdrantClient(url=u, timeout=timeout, prefer_grpc=False) for u in self.urls]
        self._rr = itertools.cycle(range(len(self.clients)))
        self._lock = threading.Lock()

    def call(self, fn):
        """Run fn(client); fail over across nodes. Raises the last error."""
        with self._lock:
            start = next(self._rr)
        order = [(start + i) % len(self.clients) for i in range(len(self.clients))]
        last_exc: Exception | None = None
        for idx in order:
            try:
                return fn(self.clients[idx])
            except Exception as exc:  # connection refused, 5xx, timeouts
                msg = str(exc)
                # A missing collection is a logical error, not a node failure.
                if "Not found" in msg or "doesn't exist" in msg:
                    raise
                last_exc = exc
                QDRANT_FAILOVERS.labels(SERVICE_NAME, self.urls[idx]).inc()
                log(logger, logging.WARNING, "qdrant node failed, trying next", node=self.urls[idx], error=msg[:200])
        assert last_exc is not None
        raise last_exc
