# Fault-tolerance test results

| Scenario | Expected behaviour | Result | Evidence |
|---|---|---|---|
| Embedding replica fails | requests routed to remaining replicas | **PASS** | killed 1 of 2 replicas; 18/18 requests returned 200 |
| Qdrant node fails | retrieval continues from replicas | **PASS** | stopped qdrant2; 12/12 requests answered with sources (avg 0.87s) |
| LLM API unavailable | bounded retries and graceful error response | **PASS** | HTTP 503 error=llm_unavailable after 15.2s (retries bounded by LLM_MAX_RETRIES) |
| Invalid document uploaded | failure logged, ingestion keeps running | **PASS** | job status=failed; 2 workers still running=True; failed list=3 |
| Duplicate document uploaded | duplicate indexing prevented | **PASS** | job status=duplicate; points before=76 after=76 |
| High concurrent load | load balancing / controlled backpressure (429), no crashes | **PASS** | 250 simultaneous requests -> 200:250 429(shed):0 other errors:0 |
| Relevant context unavailable | abstain instead of unsupported answer | **PASS** | bitcoin: abstained=True reason=low_retrieval_score; spacecraft: abstained=True reason=llm |
