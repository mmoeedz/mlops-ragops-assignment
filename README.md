# RAGOps — Scalable Insurance-Policy RAG System

### Group members

### **Rehan Kashif — BSDSF23M047**

### **Moeed Zahid — BSDSF23M049**

Production-style Retrieval-Augmented Generation over the **UBL Insurers policy wordings** (motor, home, personal accident,
domestic air travel, international travel). Two independently deployable pipelines share a Qdrant cluster; every tier is
containerised, horizontally scalable, monitored (Prometheus/Grafana), logged centrally (Loki), load-tested (Locust) and
evaluated automatically (Ragas).

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the diagram and design decisions, and [docs/REPORT.md](docs/REPORT.md)
for the technical report.

## Submission checklist (assignment section 10)

| Requirement | Where |
|---|---|
| Source code, Dockerfiles, Docker Compose | `services/`, `common/`, `services/**/Dockerfile*`, `docker-compose.yml` |
| Architecture diagram | [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (Mermaid) · [docs/screenshots/architecture.png](docs/screenshots/architecture.png) |
| Install / deploy instructions, API documentation | this README (Quick start, API) · Swagger at `http://localhost:8080/docs` |
| Dataset + 50 evaluation questions with reference answers | `data/raw/`, [eval/DATASET.md](eval/DATASET.md), `eval/dataset.jsonl` |
| Grafana dashboards, monitoring + centralized logging (live URL) | Live URL above · `infra/grafana/` · screenshots in `docs/screenshots/` |
| Load-testing scripts and results | `loadtest/` · `results/loadtest/mock/` (simulated LLM) · `results/loadtest/real/` (DeepSeek) |
| RAG evaluation scripts and results | `eval/run_eval.py`, `eval/experiments.py` · `results/eval/` |
| Fault-tolerance tests | `scripts/fault_tests.py` · [results/fault_tests.md](results/fault_tests.md) (7/7 PASS) |
| Technical report | [docs/REPORT.md](docs/REPORT.md) · **[docs/RAGOps_Technical_Report.pdf](docs/RAGOps_Technical_Report.pdf)** |

## Stack

| Component | Technology |
|---|---|
| Vector DB | Qdrant 1.13, 3-node cluster, 3 shards × replication 2, persistent volumes |
| Embeddings | `BAAI/bge-small-en-v1.5` (dense, 384-d) + `Qdrant/bm25` (sparse) via FastEmbed/ONNX — open-source, CPU |
| LLM | OpenAI-compatible API, default **DeepSeek** (`deepseek-chat`); simulated LLM for infrastructure tests |
| API | FastAPI (gateway, retrieval, embedding, generation, ingestion) |
| Orchestration | Docker Compose; nginx load balancer with DNS re-resolution |
| Cache / queue | Redis (answer cache, query-embedding cache, ingestion queue) |
| Monitoring | Prometheus, Grafana, Alertmanager, cAdvisor, redis-exporter |
| Logging | Loki + Promtail (structured JSON logs, request-id correlation) |
| Load testing | Locust |
| RAG evaluation | Ragas (faithfulness, answer relevancy, context precision/recall, answer correctness) |

## Quick start

Prerequisites: Docker Desktop / Engine with Compose v2, ~8 GB RAM free, internet (images, models, LLM API).

```bash
git clone <this repo> && cd <this repo>
python scripts/download_data.py          # fetch the 5 policy PDFs into data/raw (committed snapshot also works)
cp .env.example .env                     # then set LLM_API_KEY=<your DeepSeek key>   (never commit .env)
docker compose up --build -d             # everything, incl. auto-ingestion of data/raw
python scripts/wait_ready.py             # waits until all PDFs are indexed
```

Ask a question:

```bash
curl -s localhost:8080/query -H 'content-type: application/json' \
     -d '{"question":"Does motor insurance cover damage caused by flooding?"}' | python -m json.tool
```

| URL | What |
|---|---|
| http://localhost:8080/docs | Gateway OpenAPI (Swagger) |
| http://localhost:8080/ingest/docs | Ingestion API OpenAPI |
| http://localhost:3000 | **Grafana** dashboard "RAGOps — Insurance RAG" (anonymous viewer; admin login from `.env`) |
| http://localhost:9090 | Prometheus (alerts under *Alerts*) |
| http://localhost:9093 | Alertmanager |
| http://localhost:6333/dashboard | Qdrant UI |

**Live URL (demo):** <https://checked-guaranteed-lifestyle-released.trycloudflare.com> (Grafana, read-only; available while the demo host runs).

**Live URL for the dashboard:** `docker compose --profile tunnel up -d` then
`docker compose logs tunnel | grep trycloudflare.com` gives a public HTTPS URL for Grafana (dashboards + Loki log explorer).

### Scaling

```bash
docker compose up -d --no-recreate --scale gateway=4 --scale retrieval=4 --scale embedding=4 --scale generation=4 --scale ingestion-worker=4
docker compose restart lb      # optional: force immediate upstream re-resolution (otherwise within ~5 s)
```

### Secrets

`LLM_API_KEY` is read from `.env` (git-ignored) or from a file path in `LLM_API_KEY_FILE` (Docker secret). It is never logged;
the JSON logger masks any field whose name looks like a credential.

## API

### Gateway (`:8080`)

`POST /query`
```json
{ "question": "Does home insurance cover theft?", "top_k": 5, "hybrid": true, "collection": null, "no_cache": false }
```
Response:
```json
{
  "request_id": "9f2c…", "question": "…", "answer": "… [1][2]", "abstained": false, "abstain_reason": null,
  "sources": [{"ref": 1, "doc_name": "Home Insurance Policy Wording", "doc_id": "…", "page": 12,
               "section": "BURGLARY AND HOUSE BREAKING ENDORSEMENT", "score": 0.81, "chunk_id": "…", "cited": true, "text": "…"}],
  "top_dense_score": 0.81,
  "latency": {"retrieval_s": 0.09, "generation_s": 1.4, "llm_s": 1.38, "total_s": 1.5},
  "usage": {"prompt_tokens": 2100, "completion_tokens": 190}, "cost_usd": 0.00067, "cached": false
}
```
Status codes: `200` answer or abstention (`abstained: true`), `429` overloaded (backpressure), `503` retrieval/LLM unavailable
(`{"error": "llm_unavailable", …}`). Every response carries `X-Request-ID` — paste it into the Grafana "Request trace" panel.

### Ingestion (`:8080/ingest`)

| Endpoint | Purpose |
|---|---|
| `POST /ingest/documents` (multipart `file`) | Upload one PDF → `202 {job_id}`; indexed asynchronously by the worker pool |
| `POST /ingest/scan` `{directory, collection, chunk_size, overlap}` | Enqueue every PDF in a directory (used for experiments) |
| `GET /ingest/jobs/{id}` · `GET /ingest/jobs` · `GET /ingest/stats` | Job status (`queued/processing/done/duplicate/failed`), queue depth, failures |

Ingestion behaviour: PDF parsing (PyMuPDF) with **Tesseract OCR fallback** (Home, Motor and Personal-Accident PDFs are scanned
images) → clean → heading detection → token-window chunking (default 512 tokens / 10 % overlap, page + section metadata) →
batch embedding → upsert. **Duplicates** (same SHA-256, any file name) are skipped; a changed file with the same name **replaces**
the old version's points (incremental, versioned indexing); invalid files are logged and move to a failed list without stopping the worker.

### Internal services

`POST /embed` (embedding), `POST /retrieve` (retrieval), `POST /generate` (generation) — each also exposes `/health`, `/ready`, `/metrics`.

## Dataset and evaluation questions

* Dataset snapshot: the five PDFs at <https://ublinsurers.com/media/policy-wordings> (`scripts/download_data.py`; names in
  `data/raw/catalog.json`).
* **50 evaluation questions with manually verified reference answers and page references:** [eval/DATASET.md](eval/DATASET.md)
  (machine-readable [eval/dataset.jsonl](eval/dataset.jsonl); regenerate with `python eval/build_dataset.py`).
  Categories: 15 simple factual, 10 complex/conditional, 10 cross-document, 5 exclusions, 5 unanswerable, 5 irrelevant.

## Evaluation

```bash
# baseline evaluation (Ragas + abstention + latency) against the running stack
docker compose --profile eval run --rm evaluator python run_eval.py --label baseline
# parameter study: chunk size {256,512,1024}, overlap {0,10,20}%, top-k {3,5,10}, hybrid vs dense
docker compose --profile eval run --rm evaluator python experiments.py
```
Outputs in `results/eval/`: `<label>/summary.json`, `per_question.jsonl`, `experiments.csv|md|json`, comparison PNGs.
Latency is measured by application instrumentation (the gateway's per-stage timers), not by Ragas.
The judge LLM defaults to the same DeepSeek key (`JUDGE_*` variables to change). Quality gate for CI: `eval/check_regression.py`.

## Load testing

```bash
pip install -r loadtest/requirements.txt
python loadtest/run_matrix.py --llm mock --duration 60    # simulated LLM: infrastructure scalability (reported separately)
python loadtest/run_matrix.py --llm real --duration 60 --users 1 10 25   # real end-to-end (mind provider rate limits)
python loadtest/plot.py mock                                # graphs from actual measurements
```
The matrix scales gateway/retrieval/embedding/generation to 1, 2 and 4 replicas and runs 1/10/25/50/100 concurrent users per
setting, sampling CPU and memory per service with `docker stats`. Output: `results/loadtest/<llm>/matrix.csv`, `scalability.png`, `resources.png`.

**LLM rate limits:** DeepSeek does not publish fixed per-key request-per-minute limits — it applies dynamic throttling (HTTP 429) under
load. The generation service honours `Retry-After` and retries with exponential backoff (bounded by `LLM_MAX_RETRIES`); throttling
therefore shows up as higher latency/`llm_errors_total{reason="rate_limited"}` rather than crashes. This is why the 50/100-user
scenarios are run against the simulated LLM and reported separately from real end-to-end numbers.

## Reliability tests

```bash
python scripts/fault_tests.py          # injects failures with the Docker CLI, writes results/fault_tests.md
```
Covers: embedding replica killed · Qdrant node stopped · LLM API down · invalid PDF · duplicate PDF · 250-request burst · unanswerable context.

## Monitoring, logging, alerts

* **Metrics:** throughput, e2e latency + P50/P95/P99, per-stage latency (embed / Qdrant search / LLM), error rate, token consumption,
  LLM cost, ingestion throughput, Qdrant vector count / REST latency / memory, per-service CPU and memory (cAdvisor), healthy replicas.
* **Logs:** JSON lines with `ts, service, level, request_id, duration_ms, doc_ids, error`; all containers shipped to Loki by Promtail.
  Grafana → Explore → Loki: `{compose_service="gateway"} | json | request_id="<id>"`.
* **Alerts** (`infra/prometheus/alerts.yml`): high P95 latency, high error rate, high 5xx per service, instance down, tier unavailable,
  Qdrant node down, LLM API failures, ingestion failures, backpressure shedding.

## Repository layout

```
common/rag_common/   shared logging, metrics middleware, resilient HTTP, Qdrant fail-over pool
services/            embedding, retrieval, generation, gateway, ingestion (api + worker), mock_llm
infra/               nginx, prometheus (+alerts), alertmanager, loki, promtail, grafana (provisioned dashboard)
eval/                dataset (50 Q), Ragas runner, experiment grid, regression check
loadtest/            Locust file, replica×users matrix runner, plotting
scripts/             data download, readiness wait, fault-injection tests
tests/               unit tests (chunking, logging masking, retries, prompts)
docs/                architecture + technical report
```

## Troubleshooting

* `generation` logs "LLM_API_KEY not set" → fill `.env` and `docker compose up -d --force-recreate generation`.
* Indexing seems idle → `curl localhost:8080/ingest/jobs`; failed jobs list the reason.
* New replicas not receiving traffic → `docker compose restart lb`.
* Qdrant nodes joining the cluster take ~10–20 s after first start; workers wait for `qdrant2/3` health before creating the sharded collection.
