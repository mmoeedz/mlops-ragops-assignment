# Architecture

```mermaid
flowchart LR
  subgraph OFFLINE["Offline pipeline - ingestion"]
    PDF[(Policy PDFs<br/>data/raw + uploads)] --> IAPI[ingestion-api<br/>enqueue, 202]
    IAPI -->|job| RQ[(Redis queue<br/>reliable BLMOVE)]
    RQ --> W["ingestion-worker x N<br/>parse + OCR, clean, chunk,<br/>dedup (SHA-256), version"]
  end

  subgraph ONLINE["Online pipeline - query"]
    U([User / Locust]) --> LB{{nginx LB :8080}}
    LB --> GW["gateway x N<br/>admission control, answer cache,<br/>abstention gate, citations"]
    GW -->|retrieve| LBR{{LB :8082}} --> RET["retrieval x N<br/>query embed cache,<br/>dense + BM25 RRF"]
    GW -->|generate| LBG{{LB :8083}} --> GEN["generation x N<br/>prompt, retries, tokens, cost"]
    GEN --> LLM[[LLM API<br/>DeepSeek / mock]]
  end

  subgraph SHARED["Shared services"]
    EMB["embedding x N<br/>bge-small-en-v1.5 + BM25"]
    Q1[(qdrant1)] --- Q2[(qdrant2)] --- Q3[(qdrant3)]
    RD[(Redis<br/>cache + queue)]
  end

  W -->|embed passages| LBE{{LB :8081}}
  RET -->|embed query| LBE
  LBE --> EMB
  W -->|upsert| Q1
  RET -->|search, fail-over| Q1
  GW --- RD
  RET --- RD

  subgraph OBS["Observability (independent deployment)"]
    PROM[Prometheus] --> GRAF[Grafana]
    LOKI[Loki] --> GRAF
    PROM --> AM[Alertmanager]
    PT[Promtail] --> LOKI
    CAD[cAdvisor] --> PROM
  end
  GW -.metrics.-> PROM
  RET -.metrics.-> PROM
  EMB -.metrics.-> PROM
  GEN -.metrics.-> PROM
  W -.metrics.-> PROM
  Q1 -.metrics.-> PROM
```

## Design decisions

| Decision | Why |
|---|---|
| **One embedding service** used by both pipelines | Guarantees identical model + preprocessing for indexing and querying (`bge-small-en-v1.5`, `passage_embed` vs `query_embed`). |
| **Stateless tiers behind nginx with DNS re-resolution** | `docker compose up --scale X=N` adds replicas with no config change; failed replicas are skipped (`max_fails`, `proxy_next_upstream`). |
| **Redis queue (BLMOVE) for ingestion** | Offline work never touches the query path; jobs survive worker crashes (processing list); N workers index in parallel. |
| **Qdrant 3-node cluster, 3 shards x replication 2** | Any single node can fail and every shard still has a live replica; the client pool fails over node-by-node. |
| **Hybrid retrieval (dense + BM25, RRF)** | Policy text is full of exact terms (clause numbers, rupee limits); BM25 recovers what dense retrieval misses. Toggle per request for ablation. |
| **Abstention in two layers** | (1) retrieval-score gate saves an LLM call on off-topic questions; (2) the LLM prompt must reply with a fixed abstention sentence when the context is insufficient. |
| **Backpressure at the gateway** | Bounded in-flight semaphore -> HTTP 429 instead of unbounded queueing and timeouts. |
| **Mock LLM** | Lets infrastructure be load-tested without external rate limits/cost; results are reported separately from real RAG runs. |
| **Secrets** | `LLM_API_KEY` only via `.env` (git-ignored) or a Docker secret file (`LLM_API_KEY_FILE`); the logger masks credential-like keys. |

## Scaling matrix

| Service | Mechanism |
|---|---|
| ingestion-worker | `--scale ingestion-worker=N` (competing consumers on the Redis queue) |
| embedding / retrieval / generation / gateway | `--scale <svc>=N` behind nginx |
| Qdrant | 3 nodes, shard_number=3, replication_factor=2 |
| Monitoring stack | separate containers, own volumes, restartable without touching the app |
| Evaluation | `EVAL_WORKERS` parallel request workers + Ragas workers |
