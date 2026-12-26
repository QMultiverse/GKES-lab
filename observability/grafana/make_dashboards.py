"""
Writes the lab's Grafana dashboards (observability/grafana/dashboards/*.json) from the definitions below, so they
are reviewed as readable code. Run after changing a panel, then commit both:

    .venv\\Scripts\\python.exe observability\\grafana\\make_dashboards.py
    .venv\\Scripts\\python.exe observability\\grafana\\make_dashboards.py --check   (run.ps1 observability check)

Grafana loads the JSON files on start (provisioning/dashboards/lab.yml); changes made in its UI are not kept.
"""

import json
import sys
from pathlib import Path

OUT = Path(__file__).resolve().parent / "dashboards"
DATASOURCE = {"type": "prometheus", "uid": "prometheus"}
TAG = "gkes-lab"
LAB_TARGETS = 'job=~"grpc-server|kafka-consumer|kafka-exporter|es-exporter"'


def target(expr, legend="", instant=False, table=False, ref="A"):
    t = {"refId": ref, "datasource": DATASOURCE, "expr": expr, "legendFormat": legend or "__auto"}
    if instant or table:
        t.update(instant=True, range=False)
    if table:
        t["format"] = "table"
    return t


def timeseries(title, targets, unit="short", w=12, h=8, step=False, bars=False, description=""):
    custom = {"lineWidth": 2, "fillOpacity": 10, "showPoints": "never", "spanNulls": False}
    if step:
        custom.update(lineInterpolation="stepAfter", showPoints="always", pointSize=5)
    if bars:
        custom.update(drawStyle="bars", fillOpacity=80)
    return {"type": "timeseries", "title": title, "description": description, "datasource": DATASOURCE,
            "targets": targets, "_size": (w, h),
            "fieldConfig": {"defaults": {"unit": unit, "custom": custom}, "overrides": []},
            "options": {"legend": {"displayMode": "list", "placement": "bottom"},
                        "tooltip": {"mode": "multi", "sort": "desc"}}}


def stat(title, targets, unit="short", w=6, h=4, mappings=None, thresholds=None, description=""):
    steps = thresholds or [{"color": "green", "value": None}]
    return {"type": "stat", "title": title, "description": description, "datasource": DATASOURCE,
            "targets": targets, "_size": (w, h),
            "fieldConfig": {"defaults": {"unit": unit, "mappings": mappings or [],
                                         "thresholds": {"mode": "absolute", "steps": steps}}, "overrides": []},
            "options": {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
                        "colorMode": "background", "graphMode": "none", "textMode": "value_and_name",
                        "justifyMode": "auto", "orientation": "auto"}}


def table(title, targets, w=12, h=8, rename=None, hide=(), description=""):
    exclude = {name: True for name in ("Time", "__name__", "instance", *hide)}
    return {"type": "table", "title": title, "description": description, "datasource": DATASOURCE,
            "targets": targets, "_size": (w, h), "fieldConfig": {"defaults": {}, "overrides": []},
            "options": {"showHeader": True, "sortBy": [{"displayName": "Value", "desc": True}]},
            "transformations": [{"id": "organize", "options": {"excludeByName": exclude,
                                                                "renameByName": rename or {}}}]}


def text(title, content, w=24, h=5):
    return {"type": "text", "title": title, "_size": (w, h),
            "options": {"mode": "markdown", "content": content}}


def row(title):
    return {"type": "row", "title": title, "collapsed": False, "panels": [], "_size": (24, 1)}


UP_MAPPING = [{"type": "value", "options": {"0": {"text": "down", "color": "red"},
                                            "1": {"text": "up", "color": "green"}}}]
HEALTH_MAPPING = [{"type": "value", "options": {"0": {"text": "red", "color": "red"},
                                                "1": {"text": "yellow", "color": "yellow"},
                                                "2": {"text": "green", "color": "green"}}}]


def layout(panels):
    """Places panels left to right, wrapping at Grafana's 24 columns."""
    x = y = row_h = 0
    for i, p in enumerate(panels, start=1):
        w, h = p.pop("_size")
        if p["type"] == "row" or x + w > 24:
            x, y, row_h = 0, y + row_h, 0
        p["id"], p["gridPos"] = i, {"x": x, "y": y, "w": w, "h": h}
        x, row_h = x + w, max(row_h, h)
        if p["type"] == "row":
            x, y, row_h = 0, y + h, 0
    return panels


def dashboard(uid, title, description, panels, variables=(), time_from="now-3h", links=()):
    return {
        "uid": uid, "title": title, "description": description, "tags": [TAG], "editable": False,
        "timezone": "browser", "schemaVersion": 39, "version": 1, "refresh": "10s",
        "time": {"from": time_from, "to": "now"}, "graphTooltip": 1,
        "templating": {"list": list(variables)},
        "links": [{"type": "dashboards", "tags": [TAG], "asDropdown": False, "title": "Lab dashboards",
                   "includeVars": True, "keepTime": True},
                  {"type": "link", "title": "Jenkins", "url": "http://127.0.0.1:8090/", "targetBlank": True},
                  *links],
        "panels": layout(list(panels)),
    }


JOB_VARIABLE = {
    "name": "job", "label": "Jenkins job", "type": "query", "datasource": DATASOURCE,
    "query": {"query": "label_values(lab_build_info, job)", "refId": "job"},
    "definition": "label_values(lab_build_info, job)", "refresh": 2, "sort": 1,
    "current": {"text": "lab-all", "value": "lab-all"}, "includeAll": False, "multi": False,
}

SERVICE_HEALTH = dashboard(
    "lab-service-health", "Service health",
    "Is every part of the lab up, and how is each behaving: gRPC calls, the consumer, Elasticsearch.",
    [
        row("Targets"),
        stat("Lab targets", [target(f"up{{{LAB_TARGETS}}}", "{{job}}", instant=True)], w=16, mappings=UP_MAPPING,
             thresholds=[{"color": "red", "value": None}, {"color": "green", "value": 1}],
             description="Down whenever the lab stack is stopped: that is expected between runs."),
        stat("Elasticsearch cluster",
             [target('sum(elasticsearch_cluster_health_status{color="green"}) * 2 + '
                     'sum(elasticsearch_cluster_health_status{color="yellow"})', "status", instant=True)],
             w=8, mappings=HEALTH_MAPPING,
             thresholds=[{"color": "red", "value": None}, {"color": "yellow", "value": 1},
                         {"color": "green", "value": 2}]),
        row("gRPC service"),
        timeseries("gRPC calls per second, by method", [target("lab:grpc_requests:rate1m", "{{grpc_method}}")],
                   unit="reqps", w=8),
        timeseries("gRPC calls per second, by status code",
                   [target("sum by (grpc_code) (rate(grpc_server_handled_total[1m]))", "{{grpc_code}}")],
                   unit="reqps", w=8,
                   description="NOT_FOUND comes from the tests that ask for unknown employees on purpose."),
        timeseries("gRPC latency", [
            target("histogram_quantile(0.5, sum by (le) (rate(grpc_server_handling_seconds_bucket[1m])))", "p50"),
            target("histogram_quantile(0.95, sum by (le) (rate(grpc_server_handling_seconds_bucket[1m])))", "p95",
                   ref="B")], unit="s", w=8),
        timeseries("Employee events sent to Kafka",
                   [target("sum by (outcome) (rate(lab_grpc_events_published_total[1m]))", "{{outcome}}")],
                   unit="ops", w=12),
        timeseries("gRPC calls in flight", [target("sum by (grpc_method) (lab_grpc_in_flight_requests)",
                                                   "{{grpc_method}}")], w=12,
                   description="Calls being handled at the same moment: rises when tests run in parallel."),
        row("Java consumer and Elasticsearch"),
        timeseries("Consumer throughput", [
            target("sum(rate(lab_consumer_records_total[1m]))", "read from Kafka"),
            target("sum(rate(lab_consumer_indexed_total[1m]))", "indexed", ref="B"),
            target("sum(rate(lab_consumer_index_rejected_total[1m]))", "rejected by Elasticsearch", ref="C")],
            unit="ops", w=8),
        timeseries("Elasticsearch bulk write time", [
            target("histogram_quantile(0.5, sum by (le) (rate(lab_consumer_bulk_seconds_bucket[1m])))", "p50"),
            target("histogram_quantile(0.95, sum by (le) (rate(lab_consumer_bulk_seconds_bucket[1m])))", "p95",
                   ref="B")], unit="s", w=8),
        timeseries("Consumer JVM memory",
                   [target('sum by (area) (jvm_memory_used_bytes{job="kafka-consumer"})', "{{area}}")],
                   unit="bytes", w=8),
        timeseries("Elasticsearch documents, by index",
                   [target('sum by (index) (elasticsearch_indices_docs_primary{index=~"kafka-messages.*|test-employee.*"})',
                           "{{index}}")], w=12),
        timeseries("Elasticsearch indexing rate",
                   [target("sum(rate(elasticsearch_indices_indexing_index_total[1m]))", "documents per second")],
                   unit="ops", w=12),
    ])

PIPELINE_FLOW = dashboard(
    "lab-pipeline-flow", "Pipeline flow",
    "Messages from Kafka through the Java consumer to Elasticsearch: volume, lag, delivery time, dead letters.",
    [
        timeseries("Messages per topic",
                   [target('sum by (topic) (rate(kafka_topic_partition_current_offset{topic!="pipeline-dead-letter"}[1m]))',
                           "{{topic}}")], unit="ops", w=12),
        timeseries("Consumer lag (messages not yet processed)", [
            target('sum by (topic) (kafka_consumergroup_lag_sum{consumergroup="kafka-es-consumer"})',
                   "{{topic}} (seen by kafka-exporter)"),
            target("max(kafka_consumer_fetch_manager_records_lag_max)", "max (seen by the consumer)", ref="B")],
            w=12, description="kafka-exporter sees the lag from outside: it keeps showing it if the consumer stops."),
        timeseries("Delivery time: Kafka to indexed", [
            target("histogram_quantile(0.5, sum by (le) (rate(lab_consumer_end_to_end_seconds_bucket[1m])))", "p50"),
            target("histogram_quantile(0.95, sum by (le) (rate(lab_consumer_end_to_end_seconds_bucket[1m])))", "p95",
                   ref="B")], unit="s", w=12,
            description="From the message's Kafka timestamp until Elasticsearch accepted it."),
        timeseries("Dead letters, by reason",
                   [target("sum by (reason) (increase(lab_consumer_dead_letters_total[1m]))", "{{reason}}")],
                   w=12, bars=True,
                   description="A test run sends 4 on purpose: tampered, unsigned, wrong secret, expired."),
        timeseries("Dead-letter topic size",
                   [target('sum(kafka_topic_partition_current_offset{topic="pipeline-dead-letter"})', "messages")],
                   w=8),
        timeseries("Skipped and rejected", [
            target("sum(increase(lab_consumer_skipped_total[1m]))", "skipped (signed, not JSON)"),
            target("sum(increase(lab_consumer_index_rejected_total[1m]))", "rejected by Elasticsearch", ref="B"),
            target("sum(increase(lab_consumer_batch_retries_total[1m]))", "batches retried", ref="C")],
            w=8, bars=True),
        timeseries("Consumer records read, by topic",
                   [target("sum by (topic) (rate(lab_consumer_records_total[1m]))", "{{topic}}")], unit="ops", w=8),
    ])

TEST_TRENDS = dashboard(
    "lab-test-trends", "Test trends",
    "Each build's test telemetry (pushed by the pipeline): results, time per suite, slowest tests, delivery times.",
    [
        stat("Last build", [target('lab_build_info{job="$job"}', "#{{build}}  {{commit}}  ({{environment}})",
                                   instant=True)], w=8, mappings=[{"type": "value", "options": {"1": {"text": " "}}}],
             thresholds=[{"color": "blue", "value": None}]),
        stat("Tests", [target('lab_build_tests{job="$job"}', "{{status}}", instant=True)], w=8,
             thresholds=[{"color": "blue", "value": None}]),
        stat("Run time", [target('lab_build_duration_seconds{job="$job", suite="all"}', "all suites", instant=True)],
             unit="s", w=8, thresholds=[{"color": "blue", "value": None}]),
        timeseries("Tests by status, per build", [target('lab_build_tests{job="$job"}', "{{status}}")], w=12,
                   step=True),
        timeseries("Time per suite, per build", [target('lab_build_duration_seconds{job="$job", suite!="all"}',
                                                        "{{suite}}")], unit="s", w=12, step=True),
        timeseries("Delivery times (median of each build's waits)",
                   [target('lab_wait_seconds{job="$job", stat="median"}', "{{keyword}}")], unit="s", w=12, step=True,
                   description="The pipeline's delivery times measured by the tests' waits (telemetry.json)."),
        table("Slowest tests of the last build",
              [target('topk(10, lab_test_duration_seconds{job="$job"})', table=True)], w=12,
              rename={"Value": "seconds", "xray_key": "Xray test"}, hide=("job",)),
    ],
    variables=[JOB_VARIABLE], time_from="now-7d",
    links=[{"type": "link", "title": "Robot report of the job's last build",
            "url": "http://127.0.0.1:8090/job/${job}/lastBuild/robot/", "targetBlank": True}])

ML_INSIGHTS = dashboard(
    "lab-ml-insights", "ML Insights",
    "Machine learning on the lab's telemetry (stage 3): unusual builds, flagged tests, duplicate candidates.",
    [
        text("About this dashboard",
             "Filled in **stage 3** (machine learning): each build's anomaly score from an unsupervised model "
             "(Isolation Forest) trained on the telemetry in the S3 evidence, the tests it flags and why, and "
             "duplicate-test candidates for review. Until then the panels below show no data.", h=4),
        timeseries("Anomaly score, per build", [target('lab_ml_anomaly_score{job="$job"}', "score")], w=12,
                   step=True),
        table("Tests flagged in the last build", [target('lab_ml_flagged_test{job="$job"}', table=True)], w=12),
        table("Duplicate-test candidates", [target("lab_ml_duplicate_candidate", table=True)], w=24),
    ],
    variables=[JOB_VARIABLE], time_from="now-30d")

DASHBOARDS = {"service-health": SERVICE_HEALTH, "pipeline-flow": PIPELINE_FLOW, "test-trends": TEST_TRENDS,
              "ml-insights": ML_INSIGHTS}


def main(argv):
    OUT.mkdir(exist_ok=True)
    written = {f"{name}.json": json.dumps(board, indent=2) + "\n" for name, board in DASHBOARDS.items()}
    if "--check" in argv:
        stale = [n for n, text in written.items()
                 if not (OUT / n).exists() or (OUT / n).read_text(encoding="utf-8") != text]
        stale += [p.name for p in OUT.glob("*.json") if p.name not in written]
        for name in stale:
            print(f"{name}: differs from make_dashboards.py (run it, then commit both)")
        print(f"Dashboards: {len(written) - len(stale)} of {len(written)} match make_dashboards.py")
        return 1 if stale else 0
    for name, text in written.items():
        (OUT / name).write_text(text, encoding="utf-8")
        print(f"wrote {name} ({len(json.loads(text)['panels'])} panels)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
