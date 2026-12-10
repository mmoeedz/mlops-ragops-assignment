"""Runs the scalability matrix: replicas {1,2,4} x users {1,10,25,50,100}.

For every replica count the stateless tiers (gateway, retrieval, embedding,
generation) are scaled together with `docker compose up --scale`, then Locust
runs each scenario headless while `docker stats` samples CPU/memory per service.

  --llm mock   simulated LLM (infrastructure test; reported SEPARATELY)
  --llm real   the real LLM API (needs LLM_API_KEY; subject to its rate limits)

Results: results/loadtest/<llm>/matrix.csv + raw Locust CSVs.
  python loadtest/run_matrix.py --llm mock --duration 60
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOST = os.getenv("TARGET_HOST", "http://localhost:8080")
SCENARIOS = [("baseline", 1), ("light", 10), ("moderate", 25), ("high", 50), ("peak", 100)]
TIERS = ["gateway", "retrieval", "embedding", "generation"]


def sh(cmd: list[str], env: dict | None = None, check=True, capture=False):
    full_env = {**os.environ, **(env or {})}
    return subprocess.run(cmd, cwd=ROOT, env=full_env, check=check, text=True,
                          capture_output=capture)


def scale(n: int, llm: str) -> None:
    env = {"LLM_BASE_URL": "http://mock-llm:8000/v1"} if llm == "mock" else {}
    env.update({f"{t.upper()}_REPLICAS": str(n) for t in TIERS})
    scales = [x for t in TIERS for x in ("--scale", f"{t}={n}")]
    print(f"== scaling {TIERS} to {n} replicas (llm={llm})")
    sh(["docker", "compose", "up", "-d", "--no-deps", "--force-recreate", *scales, *TIERS], env)
    sh(["docker", "compose", "up", "-d", "lb"], env)
    sh(["docker", "compose", "restart", "lb"], env)  # re-resolve upstream DNS immediately
    wait_ready()


def wait_ready(timeout=180):
    import urllib.request
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with urllib.request.urlopen(f"{HOST}/ready", timeout=3) as r:
                if r.status == 200:
                    time.sleep(5)  # let all replicas register in the LB
                    return
        except Exception:
            time.sleep(2)
    raise RuntimeError("system did not become ready")


class StatsSampler(threading.Thread):
    """Samples `docker stats` and aggregates per compose service."""

    def __init__(self):
        super().__init__(daemon=True)
        self.samples: list[dict] = []
        self.stop_flag = threading.Event()

    def run(self):
        while not self.stop_flag.is_set():
            try:
                out = sh(["docker", "stats", "--no-stream", "--format",
                          "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}"], capture=True).stdout
                agg: dict[str, list[float]] = {}
                for line in out.strip().splitlines():
                    name, cpu, mem = line.split("|")
                    if not name.startswith("ragops-"):
                        continue
                    svc = name.removeprefix("ragops-").rsplit("-", 1)[0]
                    used = mem.split("/")[0].strip()
                    val = float(used.rstrip("MiBGiKk")) * (1024 if used.endswith("GiB") else 1 if used.endswith("MiB") else 1 / 1024)
                    agg.setdefault(svc, [0.0, 0.0])
                    agg[svc][0] += float(cpu.rstrip("%"))
                    agg[svc][1] += val
                self.samples.append({"t": time.time(), **{f"{k}_cpu": v[0] for k, v in agg.items()},
                                     **{f"{k}_mem_mb": v[1] for k, v in agg.items()}})
            except Exception:
                pass

    def summary(self) -> dict:
        out: dict[str, float] = {}
        keys = {k for s in self.samples for k in s if k != "t"}
        for k in keys:
            vals = [s[k] for s in self.samples if k in s]
            out[k] = round(sum(vals) / len(vals), 1) if vals else 0.0
            out[k + "_max"] = round(max(vals), 1) if vals else 0.0
        return out


def run_locust(users: int, duration: int, out_prefix: Path) -> dict:
    spawn = max(1, min(users, 10))
    cmd = ["locust", "-f", "loadtest/locustfile.py", "--headless", "-u", str(users), "-r", str(spawn),
           "-t", f"{duration}s", "--host", HOST, "--csv", str(out_prefix), "--only-summary"]
    sampler = StatsSampler()
    sampler.start()
    sh(cmd, check=False)
    sampler.stop_flag.set()
    sampler.join(timeout=15)
    with open(f"{out_prefix}_stats.csv", encoding="utf-8") as fh:
        row = next(r for r in csv.DictReader(fh) if r["Name"] == "Aggregated")
    reqs, fails = int(row["Request Count"]), int(row["Failure Count"])
    return {
        "requests": reqs, "failures": fails, "error_rate": round(fails / reqs, 4) if reqs else 1.0,
        "rps": round(float(row["Requests/s"]), 2), "avg_ms": round(float(row["Average Response Time"]), 1),
        "p50_ms": float(row["50%"]), "p95_ms": float(row["95%"]), "p99_ms": float(row["99%"]),
        **sampler.summary(),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", choices=["mock", "real"], default="mock")
    ap.add_argument("--replicas", nargs="*", type=int, default=[1, 2, 4])
    ap.add_argument("--users", nargs="*", type=int, default=[u for _, u in SCENARIOS])
    ap.add_argument("--duration", type=int, default=60)
    a = ap.parse_args()
    out_dir = ROOT / "results" / "loadtest" / a.llm
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    names = {u: n for n, u in SCENARIOS}
    for n in a.replicas:
        scale(n, a.llm)
        for users in a.users:
            print(f"== replicas={n} users={users} ({names.get(users, 'custom')}) for {a.duration}s")
            res = run_locust(users, a.duration, out_dir / f"r{n}_u{users}")
            row = {"llm": a.llm, "replicas": n, "users": users, "scenario": names.get(users, "custom"), **res}
            rows.append(row)
            print(json.dumps({k: row[k] for k in ("rps", "avg_ms", "p95_ms", "error_rate")}))
            time.sleep(10)  # cool-down between scenarios
    cols = sorted({k for r in rows for k in r}, key=lambda k: (k not in ("llm", "replicas", "users", "scenario"), k))
    with open(out_dir / "matrix.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {out_dir / 'matrix.csv'}")


if __name__ == "__main__":
    main()
