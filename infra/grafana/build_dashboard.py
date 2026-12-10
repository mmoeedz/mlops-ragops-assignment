"""Generates infra/grafana/dashboards/ragops.json (provisioned into Grafana).
Run: python infra/grafana/build_dashboard.py"""
import json
from pathlib import Path

P = {"type": "prometheus", "uid": "prometheus"}
L = {"type": "loki", "uid": "loki"}
SVC = "container_label_com_docker_compose_service"
_id = iter(range(1, 1000))


def ts(title, targets, x, y, w=8, h=8, unit="short", ds=P, stack=False):
    return {"id": next(_id), "type": "timeseries", "title": title, "datasource": ds,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "fieldConfig": {"defaults": {"unit": unit, "custom": {"lineWidth": 2, "fillOpacity": 10,
                                                                  "stacking": {"mode": "normal" if stack else "none"}}},
                            "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"}, "tooltip": {"mode": "multi"}},
            "targets": [{"refId": chr(65 + i), "expr": e, "legendFormat": lf, "datasource": ds}
                        for i, (e, lf) in enumerate(targets)]}


def stat(title, expr, x, y, w=4, h=4, unit="short", decimals=2, thresholds=None):
    steps = thresholds or [{"color": "green", "value": None}]
    return {"id": next(_id), "type": "stat", "title": title, "datasource": P,
            "gridPos": {"x": x, "y": y, "w": w, "h": h},
            "fieldConfig": {"defaults": {"unit": unit, "decimals": decimals,
                                         "thresholds": {"mode": "absolute", "steps": steps}}, "overrides": []},
            "options": {"colorMode": "background", "reduceOptions": {"calcs": ["lastNotNull"]}, "graphMode": "area"},
            "targets": [{"refId": "A", "expr": expr, "datasource": P}]}


def row(title, y):
    return {"id": next(_id), "type": "row", "title": title, "collapsed": False, "gridPos": {"x": 0, "y": y, "w": 24, "h": 1}}


def q(quant, metric, by="le", flt=""):
    return f"histogram_quantile({quant}, sum by ({by}) (rate({metric}_bucket{flt}[1m])))"


panels = []
y = 0
panels.append(row("Overview", y)); y += 1
panels += [
    stat("Throughput (req/s)", "sum(rate(rag_requests_total[1m]))", 0, y),
    stat("P95 latency", q(0.95, "rag_e2e_latency_seconds", flt='{outcome!="cache_hit"}'), 4, y, unit="s",
         thresholds=[{"color": "green", "value": None}, {"color": "orange", "value": 5}, {"color": "red", "value": 8}]),
    stat("Error rate", 'sum(rate(rag_requests_total{outcome="error"}[5m])) / clamp_min(sum(rate(rag_requests_total[5m])), 0.0001)',
         8, y, unit="percentunit", thresholds=[{"color": "green", "value": None}, {"color": "red", "value": 0.05}]),
    stat("Abstention rate", 'sum(rate(rag_requests_total{outcome="abstained"}[5m])) / clamp_min(sum(rate(rag_requests_total[5m])), 0.0001)',
         12, y, unit="percentunit"),
    stat("LLM cost (USD, total)", "sum(llm_cost_usd_total)", 16, y, unit="currencyUSD", decimals=4),
    stat("Vectors in Qdrant", 'max by () (qdrant_collection_points{collection="policies"})', 20, y, decimals=0),
]
y += 4
panels += [
    ts("Request throughput by outcome (req/s)", [("sum by (outcome) (rate(rag_requests_total[1m]))", "{{outcome}}")], 0, y, unit="reqps", stack=True),
    ts("End-to-end latency P50 / P95 / P99", [
        (q(0.50, "rag_e2e_latency_seconds", flt='{outcome!="cache_hit"}'), "P50"),
        (q(0.95, "rag_e2e_latency_seconds", flt='{outcome!="cache_hit"}'), "P95"),
        (q(0.99, "rag_e2e_latency_seconds", flt='{outcome!="cache_hit"}'), "P99")], 8, y, unit="s"),
    ts("Error rate by service (HTTP 5xx %)", [(
        'sum by (service) (rate(http_requests_total{status=~"5.."}[1m])) / clamp_min(sum by (service) (rate(http_requests_total[1m])), 0.0001)',
        "{{service}}")], 16, y, unit="percentunit"),
]
y += 8
panels.append(row("Pipeline stages", y)); y += 1
panels += [
    ts("Stage latency P95 (gateway view)", [(q(0.95, "rag_stage_latency_seconds", "le, stage"), "{{stage}}")], 0, y, unit="s"),
    ts("Embedding / Qdrant search / LLM latency P95", [
        (q(0.95, "embedding_latency_seconds", "le, kind"), "embed compute ({{kind}})"),
        (q(0.95, "retrieval_stage_latency_seconds", "le, stage", '{stage="search"}'), "qdrant search"),
        (q(0.95, "retrieval_stage_latency_seconds", "le, stage", '{stage="embed"}'), "query embed (incl. cache)"),
        (q(0.95, "llm_request_latency_seconds", "le"), "LLM API")], 8, y, unit="s"),
    ts("Retrieval: best dense score P50 & cache hit ratio", [
        (q(0.5, "retrieval_top_score"), "top score P50"),
        ('sum(rate(embedding_cache_total{result="hit"}[5m])) / clamp_min(sum(rate(embedding_cache_total[5m])), 0.0001)', "embedding cache hit"),
        ('sum(rate(rag_answer_cache_total{result="hit"}[5m])) / clamp_min(sum(rate(rag_answer_cache_total[5m])), 0.0001)', "answer cache hit")],
       16, y, unit="percentunit"),
]
y += 8
panels.append(row("LLM", y)); y += 1
panels += [
    ts("Token consumption (tokens/s)", [("sum by (type) (rate(llm_tokens_total[1m]))", "{{type}}")], 0, y, stack=True),
    ts("Estimated LLM cost (USD, cumulative)", [("sum by (model) (llm_cost_usd_total)", "{{model}}")], 8, y, unit="currencyUSD"),
    ts("LLM errors & retries (per min)", [("sum by (reason) (rate(llm_errors_total[1m])) * 60", "error {{reason}}"),
                                          ("sum(rate(llm_retries_total[1m])) * 60", "retries")], 16, y),
]
y += 8
panels.append(row("Ingestion (offline pipeline)", y)); y += 1
panels += [
    ts("Ingestion throughput", [("sum(rate(ingestion_chunks_indexed_total[1m]))", "chunks/s"),
                                ('sum(rate(ingestion_documents_total{status="indexed"}[5m]))', "docs/s")], 0, y),
    ts("Documents by status & failures", [("sum by (status) (ingestion_documents_total)", "{{status}}"),
                                          ("sum by (reason) (ingestion_failures_total)", "failure: {{reason}}")], 8, y),
    ts("Queue length & busy workers", [("max(ingestion_queue_length)", "queued"),
                                       ("sum(ingestion_worker_busy)", "busy workers")], 16, y),
]
y += 8
panels.append(row("Qdrant", y)); y += 1
panels += [
    ts("Vectors per collection", [("max by (collection) (qdrant_collection_points)", "{{collection}}")], 0, y),
    ts("Qdrant REST avg response time (per node)", [("max by (instance) (rest_responses_avg_duration_seconds)", "{{instance}}")], 8, y, unit="s"),
    ts("Qdrant memory resident (per node)", [("max by (instance) (memory_resident_bytes)", "{{instance}}"),
                                              (f'sum by ({SVC}) (container_fs_usage_bytes{{{SVC}=~"qdrant.*"}})', "fs {{" + SVC + "}}")],
       16, y, unit="bytes"),
]
y += 8
panels.append(row("Resources & scaling", y)); y += 1
panels += [
    ts("CPU per service (cores)", [(f'sum by ({SVC}) (rate(container_cpu_usage_seconds_total{{{SVC}!=""}}[1m]))', "{{" + SVC + "}}")], 0, y),
    ts("Memory per service", [(f'sum by ({SVC}) (container_memory_working_set_bytes{{{SVC}!=""}})', "{{" + SVC + "}}")], 8, y, unit="bytes"),
    ts("Healthy replicas per service", [("count by (job) (up == 1)", "{{job}}")], 16, y),
]
y += 8
panels.append(row("Logs & alerts", y)); y += 1
panels.append({"id": next(_id), "type": "logs", "title": "Errors & warnings (all services, Loki)", "datasource": L,
               "gridPos": {"x": 0, "y": y, "w": 16, "h": 10},
               "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending"},
               "targets": [{"refId": "A", "datasource": L,
                            "expr": '{compose_service=~".+"} | json | level=~"ERROR|WARNING|CRITICAL"'}]})
panels.append({"id": next(_id), "type": "alertlist", "title": "Active alerts", "gridPos": {"x": 16, "y": y, "w": 8, "h": 10},
               "options": {"alertInstanceLabelFilter": "", "groupMode": "default", "maxItems": 20, "showInstances": True,
                           "stateFilter": {"firing": True, "pending": True, "normal": False},
                           "viewMode": "list", "datasource": "Prometheus"}})
y += 10
panels.append({"id": next(_id), "type": "logs", "title": "Request trace (set $request_id)", "datasource": L,
               "gridPos": {"x": 0, "y": y, "w": 24, "h": 10},
               "options": {"showTime": True, "wrapLogMessage": True, "sortOrder": "Ascending"},
               "targets": [{"refId": "A", "datasource": L,
                            "expr": '{compose_service=~".+"} | json | request_id="$request_id"'}]})

dashboard = {
    "uid": "ragops-main", "title": "RAGOps — Insurance RAG", "tags": ["ragops"], "timezone": "browser",
    "schemaVersion": 39, "version": 1, "refresh": "10s", "time": {"from": "now-30m", "to": "now"},
    "templating": {"list": [{"name": "request_id", "type": "textbox", "label": "request_id", "query": "", "current": {"value": ""}}]},
    "panels": panels,
}
out = Path(__file__).parent / "dashboards" / "ragops.json"
out.write_text(json.dumps(dashboard, indent=2), encoding="utf-8")
print(f"wrote {out} ({len(panels)} panels)")
