# Technical Report — Scalable RAG System with RAGOps

### Group members

### **Rehan Kashif — BSDSF23M047**

### **Moeed Zahid — BSDSF23M049**

> **Status (2026-12-10):** the full system was deployed with `docker compose up --build -d` on a 10-vCPU / 8 GB Docker Desktop host and
> every number below was measured on it (load tests, Ragas experiments, fault-injection tests). Nothing in this report is an invented number.

## 1. Problem and dataset
Insurance Policy Q&A (coverage, exclusions, eligibility, claim procedures) over five UBL Insurers policy wordings
(motor, home, personal accident, domestic air travel, international travel). Three of the five PDFs (home, motor, personal
accident) are **scanned images with no text layer**; the ingestion pipeline therefore uses Tesseract OCR as a fallback for
pages with < 80 extractable characters. The 50-question evaluation set (`eval/DATASET.md`) was written by reading every page
of the policies; it includes a question whose honest answer is "the policy contains no checklist" (motor claim documents).

## 2. Architecture
![architecture](screenshots/architecture.png)

See [ARCHITECTURE.md](ARCHITECTURE.md). Key points: offline (ingestion API + Redis-queued workers) and online
(nginx → gateway → retrieval/generation) pipelines are separate deployables sharing one Qdrant cluster (3 nodes, 3 shards,
replication 2) and one embedding service (same model/preprocessing for index and query). Hybrid dense+BM25 retrieval with RRF,
two-layer abstention, Redis caching, bounded retries/timeouts, admission control (HTTP 429), structured logs with request IDs.

## 3. Experiments (Section 7.2)
Run: `docker compose --profile eval run --rm evaluator python experiments.py`

Grid supported by the script: chunk size {256, 512, 1024}, overlap {0, 10, 20}%, top-k {3, 5, 10}, hybrid vs dense. Run here: 4 configurations
(`--only c512_o10_k5_hybrid c256_o10_k5_hybrid c512_o10_k10_hybrid c512_o10_k5_dense`).

Measured on 2026-12-10 against the running Docker Compose stack (2 replicas per tier, 3-node Qdrant). Generator **and** Ragas judge:
DeepSeek `deepseek-chat`; Ragas 0.2.15 with the system's own embedding model for relevancy/correctness; 8 parallel evaluation workers.
Latency is the gateway's own instrumentation (`latency.total_s`), not Ragas. Ragas metrics are averaged over the 40 answerable questions;
abstention is scored separately on the 5 unanswerable and 5 irrelevant questions. Raw: `results/eval/<config>/per_question.jsonl`, `summary.json`,
`experiments.csv|md|json`.

Three parameters were varied one at a time from the baseline: **chunk size** (512 vs 256 tokens), **top-k** (5 vs 10) and **retrieval mode**
(hybrid dense+BM25 vs dense only). (Overlap and 1024-token chunks are supported by `experiments.py` but were not run for time.)

| Config | Faithfulness | Relevancy | Ctx precision | Ctx recall | Answer correctness | Abstain: unanswerable | Abstain: irrelevant | False abstention | Avg latency | P95 latency | Avg prompt tokens | Cost (50 Q) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| A — baseline (512 tok, 10 %, k=5, hybrid) | 0.69 | 0.66 | 0.54 | 0.65 | 0.60 | 100% | 100% | 25% | 0.92 s | 2.27 s | 2519 | $0.0374 |
| B — chunk 256 | 0.58 | 0.59 | 0.52 | 0.57 | 0.57 | 100% | 100% | 32% | 0.74 s | 1.45 s | 1402 | $0.0212 |
| C — top-k 10 | 0.83 | 0.72 | 0.55 | 0.81 | 0.63 | 100% | 100% | 15% | 1.05 s | 2.11 s | 3103 | $0.0462 |
| D — dense only (no BM25) | 0.69 | 0.64 | 0.49 | 0.62 | 0.54 | 100% | 100% | 28% | 0.89 s | 1.73 s | 2501 | $0.0371 |

Answer correctness per question category (number of questions the system abstained on in brackets):

| Category (n) | A | B | C | D |
|---|---|---|---|---|
| simple_factual (15) | 0.70 (2 abst.) | 0.64 (3 abst.) | 0.68 (1 abst.) | 0.58 (3 abst.) |
| complex_conditional (10) | 0.71 (1 abst.) | 0.76 (1 abst.) | 0.73 (1 abst.) | 0.76 (1 abst.) |
| cross_document (10) | 0.45 (4 abst.) | 0.37 (6 abst.) | 0.48 (3 abst.) | 0.32 (5 abst.) |
| exclusions_limitations (5) | 0.37 (3 abst.) | 0.35 (3 abst.) | 0.54 (1 abst.) | 0.42 (2 abst.) |

![quality](../results/eval/experiments_quality.png)
![tradeoff](../results/eval/experiments_tradeoff.png)

**Discussion (from the measured numbers)**

* **Abstention works in every configuration:** 100 % correct abstention on both unanswerable and irrelevant questions. Irrelevant questions
  (e.g. Bitcoin price) are stopped by the retrieval-score gate before the LLM is called (~0.05 s, $0); unanswerable in-domain questions
  (e.g. spacecraft) pass retrieval and are refused by the LLM's grounded-answer prompt.
* **The main weakness is false abstention** (25 % at baseline), concentrated in **cross-document** and **exclusions** questions, where the
  needed clauses are spread across documents and 5 chunks do not cover them all, so the model correctly says it lacks information.
* **Top-k 10 is the best configuration:** faithfulness 0.69 → 0.83, context recall 0.65 → 0.81, answer correctness 0.60 → 0.63, false
  abstention 25 % → 15 %. Cost: +23 % prompt tokens (2519 → 3103), +24 % LLM cost and +0.13 s average latency. Context precision barely
  changes (0.54 → 0.55) because hybrid RRF still ranks the relevant chunks first. **We recommend k=10** for this corpus.
* **Smaller chunks (256) hurt quality:** every Ragas metric drops (correctness 0.60 → 0.57, recall 0.65 → 0.57) and false abstentions rise to
  33 %. Policy conditions span several sentences, so 256-token chunks split clauses from their conditions. The upside is −44 % prompt tokens,
  −43 % cost and the lowest latency (0.74 s avg, 1.45 s P95). This is the cheap/fast option, not the accurate one.
* **Hybrid beats dense-only:** removing BM25 lowers context precision (0.54 → 0.49) and answer correctness (0.60 → 0.54) at the same token cost
  and similar latency. Exact policy terms (section names, limits, "burglary", "deductible") are matched better by the sparse vector.
* **Latency and cost:** retrieval is ~0.03–0.06 s, so latency and cost scale with prompt size (top-k × chunk size) through the LLM.
  50 questions cost $0.02–0.05 at DeepSeek prices, under $0.001 per query.
* **OCR caveat:** three of the five PDFs are scanned; OCR noise in those documents limits recall for the exclusion questions they hold.

## 4. Load testing (Section 8)
Run: `python loadtest/run_matrix.py --llm mock` (infrastructure; **simulated LLM, 400–1200 ms**) and `--llm real` (end-to-end).

### 4.1 Infrastructure scalability — simulated LLM (reported separately from real RAG)
Measured on 2026-12-10, Apple M-series laptop, Docker Desktop VM with **10 vCPU / 8 GB**. Simulated LLM latency 400–1200 ms,
45 s per scenario, Locust think time 0–0.5 s, `no_cache=true` (answer cache off; query-embedding cache on). The gateway, retrieval,
embedding and generation tiers were scaled together to 1, 2 and 4 replicas. Raw data: `results/loadtest/mock/` (`matrix.csv`,
per-run Locust CSVs), graphs `scalability.png` and `resources.png`. CPU columns are the mean `docker stats` % summed over the tier's replicas.

|   replicas |   users |   rps |   avg_ms |   p95_ms |   error_rate |   gateway_cpu |   retrieval_cpu |   embedding_cpu |   generation_cpu |   lb_cpu |   mock-llm_cpu |   qdrant1_cpu |
|-----------:|--------:|------:|---------:|---------:|-------------:|--------------:|----------------:|----------------:|-----------------:|---------:|---------------:|--------------:|
|          1 |       1 |  1    |    760.2 |     1200 |            0 |           1.4 |             1.7 |             2.2 |              1.4 |      0.2 |            2.9 |           1.3 |
|          1 |      10 | 10.19 |    720.9 |     1200 |            0 |           4.2 |             5.7 |             0.7 |              2.5 |      1   |            2.3 |           2.8 |
|          1 |      25 | 24.94 |    730.3 |     1200 |            0 |           8.2 |            10.9 |             1.8 |              5.4 |      1.3 |            3.8 |           4.2 |
|          1 |      50 | 48.46 |    728.9 |     1200 |            0 |          13.5 |            16.4 |             2   |              8.8 |      1.9 |            4.3 |           6.7 |
|          1 |     100 | 79.02 |    871.7 |     1300 |            0 |          19.3 |            24.7 |             1.1 |             14.4 |      3.2 |            7   |          10.5 |
|          2 |       1 |  0.94 |    770.5 |     1200 |            0 |           1.3 |             1.9 |             0.5 |              0.8 |      0.2 |            0.4 |           1.3 |
|          2 |      10 | 10.27 |    710.8 |     1200 |            0 |           6.9 |             7.4 |             3.4 |              4.7 |      1   |            3.5 |           2.8 |
|          2 |      25 | 25.05 |    725   |     1200 |            0 |           8.2 |            10.6 |             1.4 |              4.1 |      1.2 |            2.9 |           4.3 |
|          2 |      50 | 49.11 |    717.1 |     1200 |            0 |          15.9 |            18.8 |             4   |              7.3 |      2.3 |            4.9 |           7.1 |
|          2 |     100 | 91.39 |    725.6 |     1200 |            0 |          27.7 |            33.4 |             5.3 |             14   |      4   |            7.6 |          12.4 |
|          4 |       1 |  1.05 |    755.7 |     1100 |            0 |           5.4 |             6   |            18.4 |              5.5 |      0.2 |            1.1 |           1.8 |
|          4 |      10 |  9.98 |    737.8 |     1200 |            0 |           7.7 |            10.5 |            30.1 |              7.5 |      0.9 |            1.1 |           3.4 |
|          4 |      25 | 25.2  |    718.6 |     1200 |            0 |          11.1 |            11.8 |             4.2 |              8.7 |      1.4 |            3.9 |           4.2 |
|          4 |      50 | 48.56 |    721.9 |     1200 |            0 |          15.3 |            17.8 |             3.4 |             12   |      2.4 |            3.2 |           7.1 |
|          4 |     100 | 90.61 |    731.1 |     1200 |            0 |          24.9 |            30.5 |             3.2 |             18.3 |      4   |            7.2 |          12   |

Memory (MB, summed over replicas):

|   replicas |   users |   embedding_mem_mb |   gateway_mem_mb |   generation_mem_mb |   retrieval_mem_mb |
|-----------:|--------:|-------------------:|-----------------:|--------------------:|-------------------:|
|          1 |       1 |              165.5 |             48.9 |                45.5 |              128   |
|          1 |      10 |              166   |             50.3 |                46.9 |              131.6 |
|          1 |      25 |              165.9 |             52.4 |                49.4 |              134.7 |
|          1 |      50 |              165.9 |             55.9 |                53.7 |              136.7 |
|          1 |     100 |              165.9 |             60.8 |                59.3 |              138.8 |
|          2 |       1 |              328.1 |             96.8 |                90.7 |              209.4 |
|          2 |      10 |              329.3 |             99.2 |                93.7 |              215.5 |
|          2 |      25 |              329.7 |            101.5 |                94.1 |              219.1 |
|          2 |      50 |              330.7 |            106.2 |                98.6 |              221.1 |
|          2 |     100 |              328.7 |            112.6 |               106.7 |              222   |
|          4 |       1 |              811.7 |            193.6 |               181.6 |              418.2 |
|          4 |      10 |             1487.1 |            183.8 |               171.5 |              397.3 |
|          4 |      25 |             1483.9 |            187.4 |               167   |              394.9 |
|          4 |      50 |             1481.2 |            197.2 |               182.4 |              395.9 |
|          4 |     100 |             1483.5 |            204.4 |               194.2 |              397.9 |

![scalability](../results/loadtest/mock/scalability.png)
![resources](../results/loadtest/mock/resources.png)

**Findings**

* **0 errors in all 15 runs** (no 429s, no 5xx), up to 100 concurrent users.
* **Horizontal scaling helps at the top end:** with 1 replica the system saturates at 100 users (79 req/s, average latency rises from
  ~730 ms to 872 ms, P95 to 1.3 s). With 2 replicas it reaches **91 req/s at 726 ms**, i.e. latency stays at the simulated-LLM floor.
* **4 replicas give no further gain** (90.6 req/s): 100 closed-loop users with ~0.73 s service time + ~0.25 s think time can generate at most
  ~100 req/s, so the load generator and the fixed LLM latency, not the services, are the ceiling. Up to 50 users throughput equals the
  offered load for every replica count.
* **Bottleneck:** per-request time is dominated by the LLM (simulated 400–1200 ms). Our own pipeline costs ~30–60 ms (embed ~20–35 ms,
  Qdrant search ~10–15 ms, measured per stage on real queries). The busiest of our own tiers are retrieval and gateway (Python async + JSON);
  embedding CPU stays low because repeated questions hit the Redis query-embedding cache. Replicas cost memory linearly (embedding 166–370 MB
  per replica with the ONNX model loaded), which is the resource cost of scaling.
* Doubling replicas on one host shares the same 10 vCPUs, so scaling is bounded by the host; real gains need more nodes.

### 4.2 Real end-to-end (DeepSeek `deepseek-chat`)
See section 3: the 50-question evaluation runs are the real end-to-end measurements (8 parallel clients). A single real query measured
0.8–2.3 s end to end, of which >95 % is the LLM call (e.g. retrieval 0.06 s, LLM 0.75 s, total 0.83 s).
Small real-LLM load run (`python loadtest/run_matrix.py --llm real --replicas 2 --users 1 5 --duration 40`, results in
`results/loadtest/real/`):

| Replicas | Users | Requests | Throughput | Avg latency | P95 latency | Errors |
|---|---|---|---|---|---|---|
| 2 | 1 | 29 | 0.78 req/s | 1.03 s | 1.9 s | 0 % |
| 2 | 5 | 130 | 3.39 req/s | 1.20 s | 2.4 s | 0 % |

**LLM rate limits:** DeepSeek does not publish fixed per-key RPM/TPM limits; it throttles dynamically (HTTP 429) under load. We saw no 429s at
8 concurrent clients. The generation service honours `Retry-After` and retries with exponential backoff (`LLM_MAX_RETRIES=3`), so throttling
appears as extra latency and `llm_errors_total{reason="rate_limited"}` rather than failures. The 50/100-user scenarios were therefore run
against the simulated LLM and are reported separately above.

## 5. Reliability (Section 9)
Run: `python scripts/fault_tests.py` → `results/fault_tests.md`. Failures are injected with the Docker CLI against the live stack
(2 replicas per tier, 3-node Qdrant, real DeepSeek LLM; the LLM-outage case switches generation to the simulated LLM with `fail_rate=1`).

| Scenario | Expected behaviour | Result | Evidence |
|---|---|---|---|
| Embedding replica fails | requests routed to remaining replicas | **PASS** | killed 1 of 2 replicas; 18/18 requests returned 200 |
| Qdrant node fails | retrieval continues from replicas | **PASS** | stopped qdrant2; 12/12 requests answered with sources (avg 0.87s) |
| LLM API unavailable | bounded retries and graceful error response | **PASS** | HTTP 503 error=llm_unavailable after 15.2s (retries bounded by LLM_MAX_RETRIES) |
| Invalid document uploaded | failure logged, ingestion keeps running | **PASS** | job status=failed; 2 workers still running=True; failed list=3 |
| Duplicate document uploaded | duplicate indexing prevented | **PASS** | job status=duplicate; points before=76 after=76 |
| High concurrent load | load balancing / controlled backpressure (429), no crashes | **PASS** | 250 simultaneous requests -> 200:250 429(shed):0 other errors:0 |
| Relevant context unavailable | abstain instead of unsupported answer | **PASS** | bitcoin: abstained=True reason=low_retrieval_score; spacecraft: abstained=True reason=llm |

Notes:

* The first run reported 3 FAILs that were **bugs in the test harness, not the system**. (1) The Qdrant check counted a grounded abstention as a
  retrieval failure, although all 12 requests returned 200 with sources while `qdrant2` was down. (2–3) After the LLM-outage scenario recreates
  the generation replicas, the script only waited for gateway `/ready` and fired the 250-request burst before the new generation containers were
  reachable. The script now checks "200 with sources" and waits for a real answer before continuing; the re-run above passes all 7.
* LLM outage: the generation service retried 3 times with exponential backoff and the gateway returned **503 `llm_unavailable` in ~15 s** instead
  of hanging, which is the bounded-retry design (`LLM_MAX_RETRIES=3`, `LLM_TIMEOUT=45`).
* The 250-request burst was absorbed without shedding (`MAX_INFLIGHT=64` per gateway × 2 gateways, 5 s queue timeout); HTTP 429 backpressure
  takes over only beyond that.
* Ingestion is isolated from queries: while the experiment collections were indexed during live traffic, one job failed with a 502 because its
  embedding replica was being recreated; it was logged, marked `failed`, re-queued and then indexed (the dedup check skipped the already-indexed files).

## 6. Observability
Dashboard `RAGOps — Insurance RAG` (34 panels), nine alert rules, Loki log explorer.

**Live URL (Grafana dashboards + Loki logs, read-only):** <https://checked-guaranteed-lifestyle-released.trycloudflare.com>
(Cloudflare quick tunnel from the demo host; it is live while the stack runs. If it has changed, `docker compose --profile tunnel up -d`
and `docker compose logs tunnel | grep trycloudflare.com` print the current one.)

Verified on the running stack: Prometheus scrapes every replica (DNS service discovery), Qdrant, cAdvisor and Redis; the per-stage latency,
token, cost, ingestion and Qdrant panels are populated by the evaluation and load-test runs above; every container's JSON logs reach Loki
and can be filtered by `request_id` (dashboard variable `request_id`, or as admin Explore → `{compose_service="gateway"} | json | request_id="<id>"`;
anonymous live-URL viewers see the dashboard's Loki log panels but not Explore).

Known gaps seen on the dashboard: the *CPU per service* / *Memory per service* panels are empty on Docker Desktop for macOS because cAdvisor
cannot read container labels there (they work on a Linux Docker host); per-service CPU and memory were therefore measured with `docker stats`
during the load tests (section 4). The *Estimated LLM cost* panel also prices the simulated LLM's tokens during mock load tests (the three
large peaks); the real DeepSeek spend for the session is the *LLM cost (USD, total)* stat ($0.16 at the time of the screenshot).

## 7. Limitations and improvements

* OCR quality on the scanned PDFs bounds retrieval quality; a layout-aware OCR (or manual transcription) would improve it.
* The reference answers are written from the five-document snapshot; page numbers are PDF page indices.
* The retrieval-score abstention threshold (0.55 cosine on bge-small) is heuristic; calibrate it on the evaluation set (the
  `retrieval_top_score` histogram and per-question `abstain_reason` support this).
* Single nginx and single Redis are single points of failure (production: HA pair / Redis Sentinel or Cluster).
* Qdrant on a single Docker host does not give real node-failure isolation; Kubernetes with HPA and anti-affinity would.
* Not implemented: reranking, RabbitMQ/Kafka ingestion, Kubernetes, OpenTelemetry/Tempo (Redis queue and caching, hybrid search,
  document versioning and a CI regression gate *are* implemented).

## 8. Screenshots (live system, 2026-12-10)

**Grafana dashboard: overview, latency percentiles, pipeline stages, LLM tokens/cost**
![grafana 1](screenshots/grafana_1_overview_latency_llm.png)

**Grafana dashboard: ingestion, Qdrant cluster, healthy replicas**
![grafana 2](screenshots/grafana_2_ingestion_qdrant_replicas.png)

**Grafana dashboard: centralized logs from Loki (errors/warnings across services, request trace)**
![grafana 3](screenshots/grafana_3_logs.png)

**Prometheus: the 9 alert rules (high latency, error rate, 5xx, instance down, tier unavailable, Qdrant node down, LLM failures,
ingestion failures, backpressure)**
![alerts](screenshots/prometheus_alerts.png)

**Prometheus: every replica scraped (service discovery)**
![targets](screenshots/prometheus_targets.png)

**Qdrant: chunks stored with document ID, page and section metadata.** Collection `policies`: 76 points, 3 shards, replication factor 2.
Shard placement (`GET /collections/policies/cluster` on node 1):
```
local: [(0, 'Active', 23), (2, 'Active', 23)]
remote: [(0, 6434871269040709, 'Active'), (1, 6434871269040709, 'Active'), (1, 882850592684957, 'Active'), (2, 882850592684957, 'Active')]
```
![qdrant](screenshots/qdrant_cluster.png)

**REST API documentation (Swagger, `http://localhost:8080/docs`)**
![swagger](screenshots/api_swagger.png)
