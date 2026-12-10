# Technical Report — Scalable RAG System with RAGOps

> **Status:** architecture, implementation and tooling are complete. Sections marked **[TO FILL FROM RUN]** must be completed
> with the *actual measured* output of the commands given (nothing in this report is an invented number).

## 1. Problem and dataset
Insurance Policy Q&A (coverage, exclusions, eligibility, claim procedures) over five UBL Insurers policy wordings
(motor, home, personal accident, domestic air travel, international travel). Three of the five PDFs (home, motor, personal
accident) are **scanned images with no text layer**; the ingestion pipeline therefore uses Tesseract OCR as a fallback for
pages with < 80 extractable characters. The 50-question evaluation set (`eval/DATASET.md`) was written by reading every page
of the policies; it includes a question whose honest answer is "the policy contains no checklist" (motor claim documents).

## 2. Architecture
See [ARCHITECTURE.md](ARCHITECTURE.md). Key points: offline (ingestion API + Redis-queued workers) and online
(nginx → gateway → retrieval/generation) pipelines are separate deployables sharing one Qdrant cluster (3 nodes, 3 shards,
replication 2) and one embedding service (same model/preprocessing for index and query). Hybrid dense+BM25 retrieval with RRF,
two-layer abstention, Redis caching, bounded retries/timeouts, admission control (HTTP 429), structured logs with request IDs.

## 3. Experiments (Section 7.2)
Run: `docker compose --profile eval run --rm evaluator python experiments.py`

Grid: chunk size {256, 512, 1024}, overlap {0, 10, 20}%, top-k {3, 5, 10}, hybrid vs dense (8 configurations, one-factor-at-a-time
from the baseline c512/o10/k5/hybrid).

**[TO FILL FROM RUN]** paste `results/eval/experiments.md` and the plots `experiments_quality.png`, `experiments_tradeoff.png`;
add answer correctness, abstention accuracy (unanswerable / irrelevant reported separately) and cost.

Trade-off discussion to complete with the measured numbers:
* *Chunk size* — small chunks raise context precision but may split clauses/conditions (recall, correctness); large chunks add tokens
  (cost, latency) and dilute precision. Policy clauses are short and self-contained, so expect 256–512 to win.
* *Overlap* — costs index size and tokens; helps only when clauses straddle chunk boundaries.
* *Top-k* — recall vs prompt tokens/cost/latency and faithfulness (more distractors).
* *Hybrid vs dense* — BM25 helps exact-term queries (limits, clause names); costs one extra sparse query.
* *Resources* — embeddings run on CPU (ONNX); LLM cost recorded per request (`llm_cost_usd_total`).

## 4. Load testing (Section 8)
Run: `python loadtest/run_matrix.py --llm mock` (infrastructure; **simulated LLM, 400–1200 ms**) and `--llm real` (end-to-end).

**[TO FILL FROM RUN]** table from `results/loadtest/mock/matrix.csv` (throughput, avg, P95, error rate, CPU, memory for
1/2/4 replicas × 1/10/25/50/100 users) and `scalability.png`, `resources.png`; the same separately for the real LLM, with the
observed 429/rate-limit behaviour.

Expected bottlenecks to confirm or refute with the measurements: embedding service CPU (ONNX inference, `EMBED_THREADS`), the
LLM API (latency + provider throttling), nginx single instance, and Docker Desktop's shared CPU budget (replicas beyond the
host's core count cannot scale linearly — note the host's CPU count next to the results).

## 5. Reliability (Section 9)
Run: `python scripts/fault_tests.py` → `results/fault_tests.md` **[TO FILL FROM RUN]**.

## 6. Observability
Dashboard `RAGOps — Insurance RAG` (34 panels), nine alert rules, Loki log explorer. **[TO FILL]** screenshots + live URL.

## 7. Limitations and improvements
* OCR quality on the scanned PDFs bounds retrieval quality; a layout-aware OCR (or manual transcription) would improve it.
* The reference answers are written from the five-document snapshot; page numbers are PDF page indices.
* The retrieval-score abstention threshold (0.55 cosine on bge-small) is heuristic; calibrate it on the evaluation set (the
  `retrieval_top_score` histogram and per-question `abstain_reason` support this).
* Single nginx and single Redis are single points of failure (production: HA pair / Redis Sentinel or Cluster).
* Qdrant on a single Docker host does not give real node-failure isolation; Kubernetes with HPA and anti-affinity would.
* Not implemented: reranking, RabbitMQ/Kafka ingestion, Kubernetes, OpenTelemetry/Tempo (Redis queue and caching, hybrid search,
  document versioning and a CI regression gate *are* implemented).
