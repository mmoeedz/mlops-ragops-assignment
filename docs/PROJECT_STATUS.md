# Project status and how the system works

_Snapshot: 2026-12-10. Assignment: MLOps Assignment 03 — Scalable RAG System with RAGOps (Insurance Policy QA)._

**One-line status (updated 2026-12-10, evening):** the system has been **built and run end to end with Docker Compose** (macOS, Docker
Desktop 10 vCPU / 8 GB) with a real DeepSeek key. All 5 PDFs indexed (OCR on the 3 scanned ones). Measured results are committed:
Ragas experiments (`results/eval/`), load-test matrix 1/2/4 replicas × 1–100 users on the simulated LLM (`results/loadtest/mock/`), fault
tests (`results/fault_tests.md`), and they are written up in `docs/REPORT.md`. Grafana live URL is in the README. The earlier Docker failure was
specific to the Windows PC (WSL not installed). The default `TOP_K` is now 10, based on the experiments.

---

## 1. How the system works

### 1.1 Offline pipeline (ingestion) — `services/ingestion/`
1. **Source:** PDFs in `data/raw/` (auto-scanned at start-up) or uploaded to `POST /ingest/documents`. The API only enqueues a job in a
   **Redis list** and returns `202` immediately, so ingestion never blocks queries.
2. **Workers** (`worker.py`, run N replicas) pull jobs with a reliable `BLMOVE` (queue → processing list), so a crashed worker's job is not lost.
3. **Parse** (`parsing.py`): PyMuPDF text extraction. Home, Motor and Personal-Accident PDFs are scanned images, so any page with
   fewer than 80 characters goes through **OCR** (Tesseract in Docker; RapidOCR as a pure-pip fallback for native runs).
4. **Clean + chunk** (`chunking.py`): Unicode/hyphen/whitespace clean-up, heading detection, then token windows (tiktoken `cl100k_base`,
   default 512 tokens, 10 % overlap). Each chunk keeps **page and section** metadata.
5. **Embed:** batches go to the shared **embedding service** (`BAAI/bge-small-en-v1.5` dense + BM25 sparse). A contextual header
   (document title + section) is prepended to each chunk's embedding text.
6. **Index:** upsert to Qdrant with deterministic point IDs; payload = `doc_id`, `doc_name`, `page(s)`, `section`, text, chunking params.
7. **Duplicate prevention:** SHA-256 of the file — checked in Redis, in Qdrant (`doc_hash`) and guarded by a lock, so a renamed copy is
   skipped. A changed file with the **same name replaces** the older version's points (incremental, versioned indexing).
8. **Failures:** invalid/corrupt PDFs are logged, marked `failed`, pushed to a failed list; the worker keeps running.

### 1.2 Online pipeline (query) — `gateway → retrieval → generation`
1. `POST /query` hits the **nginx load balancer** → one of N **gateway** replicas.
2. **Admission control:** an in-flight semaphore; if full for 5 s the gateway answers **HTTP 429** (backpressure) instead of queueing forever.
3. **Answer cache** (Redis, optional). Bypass with `no_cache`.
4. **Retrieval service:** embeds the query through the embedding service (embedding result cached in Redis), then searches Qdrant —
   **hybrid** dense + BM25 fused with Reciprocal Rank Fusion (or dense only). The Qdrant client **fails over** across the 3 nodes.
5. **Abstention, layer 1:** if no results or the best dense cosine score < 0.55 the gateway returns the abstention answer **without calling the LLM**.
6. **Generation service:** builds a numbered-context prompt, calls the OpenAI-compatible LLM (default **DeepSeek**) with timeout,
   exponential-backoff **bounded retries**, `Retry-After` support; counts tokens and estimates cost.
   **Abstention, layer 2:** the system prompt forces a fixed "I don't have enough information…" sentence when context is insufficient.
7. Response: answer with `[n]` citations, sources (document, page, section, score, cited flag), per-stage latencies, tokens, cost, request id.
   LLM down → **503 `llm_unavailable`** (graceful, not a crash).

### 1.3 Scaling and deployment — `docker-compose.yml`
* Stateless tiers (gateway, retrieval, embedding, generation, ingestion workers) scale with `--scale`; nginx re-resolves Docker DNS so new
  replicas get traffic automatically and dead ones are skipped (`max_fails`, `proxy_next_upstream`).
* **Qdrant:** 3-node cluster, 3 shards × replication factor 2, persistent volumes.
* Health checks, resource limits, restart policies, secrets via `.env` / `LLM_API_KEY_FILE`; logger masks credential-like fields.
* **Mock LLM** (`services/mock_llm`) simulates the LLM for infrastructure/load tests (results must be reported separately from real runs).

### 1.4 Observability — `infra/`
* **Prometheus** scrapes every replica (DNS service discovery) + Qdrant + cAdvisor + Redis exporter; **9 alert rules**
  (high P95 latency, high error rate, 5xx rate, instance down, tier unavailable, Qdrant node down, LLM failures, ingestion failures, load shedding).
* **Grafana** dashboard (34 panels, auto-provisioned): throughput, P50/P95/P99, per-stage latency, errors, tokens, cost, ingestion, Qdrant, CPU/memory, replicas, logs, alerts.
* **Loki + Promtail:** every container's JSON logs (timestamp, service, request_id, duration, retrieved doc ids, errors); search by request id.

### 1.5 Evaluation, load and fault testing
* `eval/dataset.jsonl` — **50 questions** (15 simple, 10 complex, 10 cross-document, 5 exclusions, 5 unanswerable, 5 irrelevant) with reference
  answers written by reading every policy page, plus page references (`eval/DATASET.md`).
* `eval/run_eval.py` — Ragas (faithfulness, answer relevancy, context precision, context recall, answer correctness), abstention accuracy scored
  separately for unanswerable/irrelevant, latency from application instrumentation. `eval/experiments.py` runs 8 configurations
  (chunk 256/512/1024, overlap 0/10/20 %, top-k 3/5/10, hybrid vs dense). `eval/check_regression.py` + `.github/workflows/ci.yml` = CI quality gate.
* `loadtest/` — Locust file, matrix runner (1/2/4 replicas × 1/10/25/50/100 users, CPU/memory sampling), plot script.
* `scripts/fault_tests.py` — injects the 7 failure scenarios from the assignment and writes PASS/FAIL with evidence.

---

## 2. What is done

| Area | Status |
|---|---|
| Dataset: 5 UBL policy PDFs downloaded to `data/raw` + catalog | ✅ done |
| Shared library (JSON logging, metrics middleware, resilient HTTP, Qdrant fail-over) | ✅ written |
| Embedding, retrieval, generation, gateway, ingestion API + worker, mock LLM | ✅ written |
| nginx LB, Docker Compose (Qdrant cluster, Redis, full monitoring stack), Dockerfiles | ✅ written, `docker compose config` validates |
| Prometheus config + 9 alerts, Alertmanager, Loki, Promtail, Grafana dashboard + provisioning | ✅ written, YAML/JSON validated |
| 50-question evaluation set with verified reference answers and page refs | ✅ done |
| Ragas runner, experiment grid, regression check, CI workflow | ✅ written (never executed) |
| Locust test, replica-matrix runner, plotting | ✅ written (never executed) |
| Fault-injection test script (7 scenarios) | ✅ written (never executed) |
| Unit tests (chunking, log masking, retries, prompts, invalid PDF) | ✅ **9/9 passing** |
| README, architecture diagram, technical-report skeleton | ✅ written |
| Native (no-Docker) mode: Qdrant Windows binary, `native/start.py`, `native/ingest_direct.py`, RapidOCR fallback | 🟡 written; started successfully (see below) |
| Code pushed to GitHub (private) | ✅ <https://github.com/mmoeedz/mlops-ragops-assignment> |

**Native-mode progress (partial):** Qdrant 1.13.4 started and reported ready; the retrieval, generation, gateway and mock-LLM services all
started cleanly. The embedding service was still downloading its model (slow network) when work was stopped, so no PDF was indexed and no
query was answered.

---

## 3. What is left

**Blocking everything else**
1. Get the system running: either Docker (Docker Desktop failed on this PC — Windows Subsystem for Linux is not installed) or finish
   native mode (let the embedding model finish downloading, run `python native/ingest_direct.py`, confirm OCR works on the 3 scanned PDFs).
2. Create `.env` with a real `LLM_API_KEY` (DeepSeek). None has been supplied yet, so no real-LLM run is possible.

**Then, in order**
3. Fix whatever the first real run exposes (the code has only been unit-tested and syntax-checked).
4. Verify ingestion (chunk counts, OCR text quality, dedup, versioning) and spot-check answers + citations.
5. Run `scripts/fault_tests.py` (needs Docker for replica/node kills) → `results/fault_tests.md`.
6. Run the baseline Ragas evaluation, then `experiments.py` → fill Section 3 of `docs/REPORT.md` with the **actual** numbers and trade-off discussion.
7. Run the load matrix against the **mock** LLM (1/2/4 replicas) and a smaller one against the **real** LLM; plot; document bottlenecks and the
   LLM rate limits observed → Section 4 of the report. (Replica scaling needs Docker; native mode runs single replicas only.)
8. Capture Grafana screenshots, publish a live URL (`docker compose --profile tunnel up -d`), and record the live demo.
9. Finalise `docs/REPORT.md` (results, bottlenecks, limitations, improvements) and tag the submission.

**Not implemented (optional bonus items):** reranking, RabbitMQ/Kafka ingestion, Kubernetes + HPA, OpenTelemetry/Tempo tracing.
(Implemented bonus items: Redis caching, hybrid dense+sparse search, document versioning/incremental indexing, CI quality-regression gate.)

## 4. Known risks / caveats
* Library versions in the Dockerfiles are pinned but untested together; first build may need small fixes.
* nginx `server … resolve` needs nginx ≥ 1.27.3 (image pinned to 1.27.4).
* Abstention threshold (0.55) is a heuristic; calibrate it on the evaluation set.
* Replica scaling results on Docker Desktop are bounded by the host's CPU cores — report the core count next to the numbers.
* The reference answers describe a five-document snapshot; if the instructor supplies a different snapshot the dataset must be re-checked.
