"""Fail (exit 1) if a quality metric regressed vs the stored baseline.
  python eval/check_regression.py results/eval/ci/summary.json eval/baseline.json [tolerance]"""
import json
import sys

METRICS = ["faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness",
           "abstention_accuracy_unanswerable", "abstention_accuracy_irrelevant"]


def main(current_path, baseline_path, tol=0.05):
    cur, base = json.load(open(current_path)), json.load(open(baseline_path))
    bad = []
    for m in METRICS:
        if cur.get(m) is None or base.get(m) is None:
            continue
        delta = cur[m] - base[m]
        print(f"{m:38s} baseline={base[m]:.3f} current={cur[m]:.3f} delta={delta:+.3f}")
        if delta < -tol:
            bad.append(m)
    if bad:
        sys.exit(f"REGRESSION in: {', '.join(bad)}")
    print("no quality regression")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.05)
