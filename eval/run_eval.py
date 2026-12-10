"""Automated RAG evaluation (Ragas) + abstention evaluation.

1. Sends every question in dataset.jsonl to the running system (parallel workers).
2. Scores answerable questions with Ragas: faithfulness, answer relevancy,
   context precision, context recall, answer correctness.
3. Scores abstention separately for `unanswerable` and `irrelevant` questions.
4. Records application-measured latency (from the gateway response).

Usage (inside the evaluator container, or locally with GATEWAY_URL set):
  python run_eval.py --label baseline
  python run_eval.py --label c256_k5 --collection exp_c256_o10 --top-k 5 --hybrid true
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import sys
import time
from pathlib import Path

import httpx

HERE = Path(__file__).parent
GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8080").rstrip("/")
EMBEDDING_URL = os.getenv("EMBEDDING_URL", "http://lb:8081").rstrip("/")
RESULTS_DIR = Path(os.getenv("RESULTS_DIR", "/results" if Path("/results").exists() else HERE.parent / "results")) / "eval"
WORKERS = int(os.getenv("EVAL_WORKERS", "4"))
UNANSWERABLE = {"unanswerable", "irrelevant"}


def load_dataset(path: Path) -> list[dict]:
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


async def ask(client: httpx.AsyncClient, sem: asyncio.Semaphore, item: dict, params: dict) -> dict:
    body = {"question": item["question"], "no_cache": True, **params}
    async with sem:
        t0 = time.perf_counter()
        for attempt in range(3):
            try:
                resp = await client.post(f"{GATEWAY_URL}/query", json=body, timeout=180)
                if resp.status_code in (429, 503) and attempt < 2:
                    await asyncio.sleep(2 * (attempt + 1))
                    continue
                data = resp.json()
                break
            except httpx.HTTPError as exc:
                data = {"error": str(exc)}
                await asyncio.sleep(2)
        wall = time.perf_counter() - t0
    ok = "answer" in data
    return {
        **item,
        "response": data.get("answer", ""),
        "abstained": bool(data.get("abstained")) if ok else None,
        "abstain_reason": data.get("abstain_reason"),
        "retrieved_contexts": [s["text"] for s in data.get("sources", [])],
        "retrieved_sources": [{"doc": s["doc_name"], "page": s["page"], "score": s["score"], "cited": s["cited"]}
                              for s in data.get("sources", [])],
        "latency_s": (data.get("latency") or {}).get("total_s", wall),
        "retrieval_s": (data.get("latency") or {}).get("retrieval_s"),
        "generation_s": (data.get("latency") or {}).get("generation_s"),
        "cost_usd": data.get("cost_usd") or 0.0,
        "prompt_tokens": (data.get("usage") or {}).get("prompt_tokens", 0),
        "completion_tokens": (data.get("usage") or {}).get("completion_tokens", 0),
        "error": None if ok else data.get("error") or data.get("detail") or "unknown",
    }


async def collect(dataset: list[dict], params: dict) -> list[dict]:
    sem = asyncio.Semaphore(WORKERS)
    async with httpx.AsyncClient() as client:
        return await asyncio.gather(*(ask(client, sem, it, params) for it in dataset))


def ragas_scores(rows: list[dict]) -> list[dict]:
    """Run Ragas on answerable questions. Returns per-row metric dicts."""
    from langchain_core.embeddings import Embeddings
    from langchain_openai import ChatOpenAI
    from ragas import EvaluationDataset, RunConfig, evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.llms import LangchainLLMWrapper
    from ragas.metrics import (AnswerCorrectness, Faithfulness, LLMContextPrecisionWithReference,
                               LLMContextRecall, ResponseRelevancy)

    class ServiceEmbeddings(Embeddings):
        """Same open-source model the system uses, via the embedding service."""

        def _call(self, texts, kind):
            out = []
            for i in range(0, len(texts), 64):
                r = httpx.post(f"{EMBEDDING_URL}/embed", json={"texts": texts[i:i + 64], "kind": kind}, timeout=60)
                r.raise_for_status()
                out.extend(r.json()["dense"])
            return out

        def embed_documents(self, texts):
            return self._call(texts, "passage")

        def embed_query(self, text):
            return self._call([text], "query")[0]

    api_key = os.getenv("JUDGE_API_KEY") or os.getenv("LLM_API_KEY")
    if not api_key:
        sys.exit("JUDGE_API_KEY (or LLM_API_KEY) is required for Ragas scoring")
    llm = LangchainLLMWrapper(ChatOpenAI(model=os.getenv("JUDGE_MODEL", "deepseek-chat"),
                                         base_url=os.getenv("JUDGE_BASE_URL", "https://api.deepseek.com/v1"),
                                         api_key=api_key, temperature=0, timeout=120, max_retries=3))
    emb = LangchainEmbeddingsWrapper(ServiceEmbeddings())
    metrics = [Faithfulness(llm=llm), ResponseRelevancy(llm=llm, embeddings=emb, strictness=1),
               LLMContextPrecisionWithReference(llm=llm), LLMContextRecall(llm=llm),
               AnswerCorrectness(llm=llm, embeddings=emb)]
    ds = EvaluationDataset.from_list([{
        "user_input": r["question"], "response": r["response"] or "",
        "retrieved_contexts": r["retrieved_contexts"] or [""], "reference": r["reference"]} for r in rows])
    result = evaluate(ds, metrics=metrics, run_config=RunConfig(max_workers=WORKERS * 2, timeout=240, max_retries=4),
                      show_progress=True, raise_exceptions=False)
    df = result.to_pandas()
    rename = {"faithfulness": "faithfulness", "answer_relevancy": "answer_relevancy",
              "llm_context_precision_with_reference": "context_precision", "context_recall": "context_recall",
              "answer_correctness": "answer_correctness"}
    out = []
    for _, rec in df.iterrows():
        out.append({new: (None if rec.get(old) != rec.get(old) else float(rec.get(old)))  # NaN -> None
                    for old, new in rename.items() if old in df.columns})
    return out


def _mean(vals):
    vals = [v for v in vals if v is not None]
    return round(statistics.fmean(vals), 4) if vals else None


def _pct(vals, p):
    vals = sorted(v for v in vals if v is not None)
    if not vals:
        return None
    k = max(0, min(len(vals) - 1, round(p / 100 * (len(vals) - 1))))
    return round(vals[k], 3)


def summarise(label: str, params: dict, rows: list[dict]) -> dict:
    ans = [r for r in rows if r["category"] not in UNANSWERABLE]
    neg = [r for r in rows if r["category"] in UNANSWERABLE]
    lat = [r["latency_s"] for r in rows if r["error"] is None]
    summary = {
        "label": label, **params, "n": len(rows), "errors": sum(r["error"] is not None for r in rows),
        **{m: _mean(r.get(m) for r in ans) for m in
           ("faithfulness", "answer_relevancy", "context_precision", "context_recall", "answer_correctness")},
        "abstention_accuracy_unanswerable": _mean(float(bool(r["abstained"])) for r in neg if r["category"] == "unanswerable"),
        "abstention_accuracy_irrelevant": _mean(float(bool(r["abstained"])) for r in neg if r["category"] == "irrelevant"),
        "false_abstention_rate": _mean(float(bool(r["abstained"])) for r in ans),
        "latency_avg_s": _mean(lat), "latency_p50_s": _pct(lat, 50), "latency_p95_s": _pct(lat, 95),
        "avg_prompt_tokens": _mean(r["prompt_tokens"] for r in rows),
        "avg_completion_tokens": _mean(r["completion_tokens"] for r in rows),
        "total_cost_usd": round(sum(r["cost_usd"] for r in rows), 6),
    }
    by_cat = {}
    for cat in sorted({r["category"] for r in rows}):
        sub = [r for r in rows if r["category"] == cat]
        by_cat[cat] = {"n": len(sub), "abstained": sum(bool(r["abstained"]) for r in sub),
                       "answer_correctness": _mean(r.get("answer_correctness") for r in sub),
                       "faithfulness": _mean(r.get("faithfulness") for r in sub)}
    summary["by_category"] = by_cat
    return summary


def run(label: str, params: dict, dataset_path: Path = HERE / "dataset.jsonl", skip_ragas: bool = False) -> dict:
    dataset = load_dataset(dataset_path)
    print(f"[{label}] querying {len(dataset)} questions with {WORKERS} workers, params={params}")
    rows = asyncio.run(collect(dataset, params))
    ans_idx = [i for i, r in enumerate(rows) if r["category"] not in UNANSWERABLE and r["error"] is None]
    if not skip_ragas and ans_idx:
        print(f"[{label}] ragas scoring {len(ans_idx)} answerable questions")
        scores = ragas_scores([rows[i] for i in ans_idx])
        for i, s in zip(ans_idx, scores):
            rows[i].update(s)
    summary = summarise(label, params, rows)
    out = RESULTS_DIR / label
    out.mkdir(parents=True, exist_ok=True)
    (out / "per_question.jsonl").write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "by_category"}, indent=2))
    return summary


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--label", default="baseline")
    ap.add_argument("--collection")
    ap.add_argument("--top-k", type=int)
    ap.add_argument("--hybrid", choices=["true", "false"])
    ap.add_argument("--dataset", default=str(HERE / "dataset.jsonl"))
    ap.add_argument("--skip-ragas", action="store_true", help="only latency + abstention")
    a = ap.parse_args()
    params = {}
    if a.collection:
        params["collection"] = a.collection
    if a.top_k:
        params["top_k"] = a.top_k
    if a.hybrid:
        params["hybrid"] = a.hybrid == "true"
    run(a.label, params, Path(a.dataset), a.skip_ragas)


if __name__ == "__main__":
    main()
