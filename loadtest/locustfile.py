"""Locust load test for POST /query.

Questions are drawn from the evaluation dataset (answerable + unanswerable mix)
with no_cache=true so every request exercises the full pipeline
(embedding -> Qdrant -> LLM). Set CACHE=1 to allow the Redis answer cache.

  locust -f loadtest/locustfile.py --headless -u 10 -r 5 -t 60s --host http://localhost:8080
"""
import json
import os
import random
from pathlib import Path

from locust import HttpUser, between, events, task

DATASET = Path(os.getenv("DATASET", Path(__file__).parent.parent / "eval" / "dataset.jsonl"))
QUESTIONS = [json.loads(l)["question"] for l in DATASET.read_text(encoding="utf-8").splitlines() if l.strip()]
USE_CACHE = os.getenv("CACHE", "0") == "1"
THINK_MIN = float(os.getenv("THINK_MIN", "0.0"))
THINK_MAX = float(os.getenv("THINK_MAX", "0.5"))


class RagUser(HttpUser):
    wait_time = between(THINK_MIN, THINK_MAX)

    @task
    def ask(self):
        q = random.choice(QUESTIONS)
        with self.client.post("/query", json={"question": q, "no_cache": not USE_CACHE}, name="/query",
                              catch_response=True, timeout=120) as r:
            if r.status_code == 200:
                r.success()
            elif r.status_code == 429:
                r.failure("429 backpressure")
            else:
                r.failure(f"HTTP {r.status_code}")


@events.test_start.add_listener
def _start(environment, **_):
    print(f"[locust] {len(QUESTIONS)} questions, cache={'on' if USE_CACHE else 'off'}")
