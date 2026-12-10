"""Block until the API is ready AND the policy collection has been indexed.
  python scripts/wait_ready.py [timeout_s]"""
import json
import sys
import time
import urllib.request

GW = "http://localhost:8080"


def get(path):
    with urllib.request.urlopen(GW + path, timeout=5) as r:
        return json.loads(r.read())


def main(timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            get("/ready")
            s = get("/ingest/stats")
            jobs = get("/ingest/jobs")
            done = [j for j in jobs if j.get("status") in ("done", "duplicate")]
            print(f"queue={s['queued']} processing={s['processing']} failed={s['failed']} indexed_docs={len(done)}")
            if jobs and s["queued"] == 0 and s["processing"] == 0 and done:
                print("ready")
                return
        except Exception as exc:
            print("waiting:", type(exc).__name__)
        time.sleep(10)
    sys.exit("timeout waiting for the stack")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 900)
