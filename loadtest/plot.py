"""Comparative graphs from results/loadtest/<llm>/matrix.csv (actual measurements).
  python loadtest/plot.py mock      python loadtest/plot.py real"""
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parent.parent


def main(llm: str):
    d = ROOT / "results" / "loadtest" / llm
    df = pd.read_csv(d / "matrix.csv")
    panels = [("rps", "Throughput (req/s)"), ("avg_ms", "Average latency (ms)"), ("p95_ms", "P95 latency (ms)"),
              ("error_rate", "Error rate")]
    fig, axes = plt.subplots(2, 2, figsize=(12, 8))
    for ax, (col, title) in zip(axes.flat, panels):
        for n, g in df.groupby("replicas"):
            g = g.sort_values("users")
            ax.plot(g["users"], g[col], marker="o", label=f"{n} replica{'s' if n > 1 else ''}")
        ax.set_title(title)
        ax.set_xlabel("concurrent users")
        ax.grid(alpha=0.3)
        ax.legend()
    fig.suptitle(f"Scalability: 1 vs 2 vs 4 replicas ({'SIMULATED LLM — infrastructure only' if llm == 'mock' else 'real LLM API'})")
    fig.tight_layout()
    fig.savefig(d / "scalability.png", dpi=130)

    res_cols = [c for c in df.columns if c.endswith("_cpu") and not c.endswith("_max") and c.split("_")[0] in
                ("gateway", "retrieval", "embedding", "generation")]
    if res_cols:
        peak = df[df["users"] == df["users"].max()].sort_values("replicas")
        fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
        for c in res_cols:
            axes[0].plot(peak["replicas"], peak[c], marker="o", label=c.removesuffix("_cpu"))
            m = c.replace("_cpu", "_mem_mb")
            if m in peak:
                axes[1].plot(peak["replicas"], peak[m], marker="o", label=c.removesuffix("_cpu"))
        axes[0].set_title("Total CPU % per service (peak load)")
        axes[1].set_title("Total memory (MiB) per service (peak load)")
        for ax in axes:
            ax.set_xlabel("replicas")
            ax.grid(alpha=0.3)
            ax.legend()
        fig.tight_layout()
        fig.savefig(d / "resources.png", dpi=130)
    print("wrote", d / "scalability.png")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "mock")
