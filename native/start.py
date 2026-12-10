"""Start the RAG stack natively on Windows/Linux without Docker.

Qdrant (tools/qdrant/qdrant.exe, started separately) + embedding, retrieval, generation, gateway
(+ optional mock LLM) as plain uvicorn processes. Redis is not required: caches degrade gracefully.

  python native/start.py --llm mock      # simulated LLM
  python native/start.py --llm real      # needs LLM_API_KEY in the environment / .env
  python native/start.py --stop
"""
import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOGS = ROOT / "native" / "logs"
PIDS = ROOT / "native" / "pids.txt"
PORTS = {"embedding": 8001, "retrieval": 8002, "generation": 8003, "mock_llm": 8004, "gateway": 8080}


def load_dotenv():
    env = {}
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def stop():
    if PIDS.exists():
        for pid in PIDS.read_text().split():
            subprocess.run(["taskkill", "/F", "/T", "/PID", pid], capture_output=True) if os.name == "nt" else os.kill(int(pid), signal.SIGTERM)
        PIDS.unlink()
        print("stopped")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--llm", choices=["mock", "real"], default="mock")
    ap.add_argument("--stop", action="store_true")
    a = ap.parse_args()
    if a.stop:
        return stop()
    LOGS.mkdir(parents=True, exist_ok=True)
    base = {**os.environ, **load_dotenv(), "PYTHONPATH": str(ROOT / "common"), "PYTHONUNBUFFERED": "1",
            "QDRANT_URLS": "http://localhost:6333", "EMBEDDING_URL": f"http://localhost:{PORTS['embedding']}",
            "RETRIEVAL_URL": f"http://localhost:{PORTS['retrieval']}", "GENERATION_URL": f"http://localhost:{PORTS['generation']}",
            "REDIS_URL": "redis://localhost:6379/0", "FASTEMBED_CACHE": str(ROOT / "native" / "models")}
    if a.llm == "mock":
        base["LLM_BASE_URL"] = f"http://localhost:{PORTS['mock_llm']}/v1"
    svcs = ["embedding", "retrieval", "generation", "gateway"] + (["mock_llm"] if a.llm == "mock" else [])
    pids = []
    for s in svcs:
        env = {**base, "SERVICE_NAME": s.replace("_", "-")}
        log = open(LOGS / f"{s}.log", "w")
        p = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(PORTS[s])],
                             cwd=ROOT / "services" / s, env=env, stdout=log, stderr=subprocess.STDOUT)
        pids.append(p.pid)
        print(f"started {s} on :{PORTS[s]} (pid {p.pid})")
    PIDS.write_text(" ".join(map(str, pids)))


if __name__ == "__main__":
    main()
