# Fault-tolerance test results

| Scenario | Expected behaviour | Result | Evidence |
|---|---|---|---|
| Invalid document uploaded | failure logged, ingestion keeps running | **PASS** | job status=failed; 2 workers still running=True; failed list=1 |
| Duplicate document uploaded | duplicate indexing prevented | **PASS** | job status=duplicate; points before=76 after=76 |
