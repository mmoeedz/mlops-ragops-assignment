"""Parameter experiments: chunk size, overlap, top-k and hybrid vs dense retrieval.

Each chunking configuration is indexed into its own Qdrant collection by the
ingestion workers (in parallel with live traffic), then evaluated with Ragas.
Writes results/eval/experiments.csv, experiments.md and comparison plots.

  docker compose --profile eval run --rm evaluator python experiments.py
  docker compose --profile eval run --rm evaluator python experiments.py --only c512_o10_k5_hybrid c256_o10_k5_hybrid
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import time

import httpx

import run_eval

INGEST_URL = os.getenv("INGEST_URL", "http://lb:80/ingest").rstrip("/")

# (label, chunk_size, overlap, top_k, hybrid)
CONFIGS = [
    ("c512_o10_k5_hybrid", 512, 0.10, 5, True),    # baseline
    ("c256_o10_k5_hybrid", 256, 0.10, 5, True),    # chunk size
    ("c1024_o10_k5_hybrid", 1024, 0.10, 5, True),
    ("c512_o0_k5_hybrid", 512, 0.0, 5, True),      # overlap
    ("c512_o20_k5_hybrid", 512, 0.20, 5, True),
    ("c512_o10_k3_hybrid", 512, 0.10, 3, True),    # top-k
    ("c512_o10_k10_hybrid", 512, 0.10, 10, True),
    ("c512_o10_k5_dense", 512, 0.10, 5, False),    # retrieval mode
]

COLS = ["label", "chunk_size", "overlap", "top_k", "hybrid", "faithfulness", "answer_relevancy", "context_precision",
        "context_recall", "answer_correctness", "abstention_accuracy_unanswerable", "abstention_accuracy_irrelevant",
        "false_abstention_rate", "latency_avg_s", "latency_p95_s", "avg_prompt_tokens", "total_cost_usd", "errors"]


def collection_name(chunk: int, overlap: float) -> str:
    return f"exp_c{chunk}_o{int(round(overlap * 100))}"


def index(collection: str, chunk: int, overlap: float) -> None:
    r = httpx.post(f"{INGEST_URL}/scan", json={"collection": collection, "chunk_size": chunk, "overlap": overlap}, timeout=30)
    r.raise_for_status()
    jobs = [j["job_id"] for j in r.json()["jobs"]]
    print(f"  indexing {collection}: {len(jobs)} jobs")
    deadline = time.time() + 1800
    while time.time() < deadline:
        states = [httpx.get(f"{INGEST_URL}/jobs/{j}", timeout=10).json().get("status") for j in jobs]
        if all(s in ("done", "duplicate", "failed") for s in states):
            print(f"  {collection}: {states}")
            return
        time.sleep(3)
    raise TimeoutError(f"indexing {collection} did not finish")


def plot(rows: list[dict], out_dir) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    metrics = ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness"]
    labels = [r["label"] for r in rows]
    fig, ax = plt.subplots(figsize=(13, 5))
    w = 0.16
    for i, m in enumerate(metrics):
        ax.bar([x + i * w for x in range(len(rows))], [r.get(m) or 0 for r in rows], w, label=m)
    ax.set_xticks([x + 2 * w for x in range(len(rows))], labels, rotation=25, ha="right")
    ax.set_ylim(0, 1)
    ax.set_title("Ragas metrics per configuration")
    ax.legend(ncol=5, fontsize=8, loc="lower center")
    fig.tight_layout()
    fig.savefig(out_dir / "experiments_quality.png", dpi=130)

    fig, ax = plt.subplots(figsize=(7, 5))
    for r in rows:
        ax.scatter(r.get("latency_avg_s") or 0, r.get("answer_correctness") or 0, s=60)
        ax.annotate(r["label"], (r.get("latency_avg_s") or 0, r.get("answer_correctness") or 0), fontsize=7)
    ax.set_xlabel("avg latency (s)")
    ax.set_ylabel("answer correctness")
    ax.set_title("Quality vs latency trade-off")
    fig.tight_layout()
    fig.savefig(out_dir / "experiments_tradeoff.png", dpi=130)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--skip-index", action="store_true")
    a = ap.parse_args()
    configs = [c for c in CONFIGS if not a.only or c[0] in a.only]
    indexed = set()
    rows = []
    for label, chunk, overlap, k, hybrid in configs:
        col = collection_name(chunk, overlap)
        if not a.skip_index and col not in indexed:
            index(col, chunk, overlap)
            indexed.add(col)
        s = run_eval.run(label, {"collection": col, "top_k": k, "hybrid": hybrid})
        rows.append({**s, "chunk_size": chunk, "overlap": overlap, "top_k": k, "hybrid": hybrid})

    out = run_eval.RESULTS_DIR
    out.mkdir(parents=True, exist_ok=True)
    with open(out / "experiments.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    md = ["| " + " | ".join(COLS) + " |", "|" + "---|" * len(COLS)]
    md += ["| " + " | ".join("" if r.get(c) is None else str(r.get(c)) for c in COLS) + " |" for r in rows]
    (out / "experiments.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (out / "experiments.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    plot(rows, out)
    print("\n".join(md))


if __name__ == "__main__":
    main()
