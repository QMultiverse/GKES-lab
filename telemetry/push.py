"""
Sends a build's telemetry to Pushgateway (observability, docs/design/stage-2-observability.md), where Prometheus
collects it every 5 s: Grafana's Test trends dashboard draws each build as a step. Grouped by Jenkins job ("local"
outside Jenkins), so each job's last build replaces its previous push.

    lab_build_info{build, commit, environment, test_plan, xray_test_execution}   1
    lab_build_tests{status}                       passed, failed, skipped
    lab_build_duration_seconds{suite}             each suite's time, and suite="all" for the whole run
    lab_test_duration_seconds{suite, test, xray_key}
    lab_wait_seconds{keyword, stat}               the waits' min, median and max (the pipeline's delivery times)
    lab_build_last_push_timestamp_seconds         when it was pushed
"""

import os
import statistics
import time

from prometheus_client import CollectorRegistry, Gauge, push_to_gateway

DEFAULT_URL = "http://127.0.0.1:9091"


def url():
    return (os.environ.get("PUSHGATEWAY_URL") or DEFAULT_URL).rstrip("/")


def job_of(doc):
    return doc["build"]["job"] or "local"


def registry_for(doc, now=None):
    """The gauges for one telemetry document, in a registry of their own."""
    b = doc["build"]
    registry = CollectorRegistry()
    info = Gauge("lab_build_info", "The build these figures belong to", ["build", "commit", "environment",
                                                                         "test_plan", "xray_test_execution"],
                 registry=registry)
    info.labels(b["build"], b["commit"][:7], b["environment"], b["test_plan"],
                b["xray_test_execution"] or "").set(1)
    tests = Gauge("lab_build_tests", "Tests by status", ["status"], registry=registry)
    for status in ("passed", "failed", "skipped"):
        tests.labels(status).set(b[status])
    duration = Gauge("lab_build_duration_seconds", "Time per suite (all: the whole run)", ["suite"],
                     registry=registry)
    duration.labels("all").set(b["elapsed_s"])
    for suite, seconds in b["suite_elapsed"].items():
        duration.labels(suite).set(seconds)
    per_test = Gauge("lab_test_duration_seconds", "Each test's time", ["suite", "test", "xray_key"],
                     registry=registry)
    for t in doc["tests"]:
        per_test.labels(t["suite"], t["test_name"], t["xray_key"] or "").set(t["elapsed_s"])
    waits = Gauge("lab_wait_seconds", "The waits' times: the pipeline's delivery times", ["keyword", "stat"],
                  registry=registry)
    by_keyword = {}
    for w in doc["waits"]:
        by_keyword.setdefault(w["keyword"], []).append(w["elapsed_s"])
    for keyword, secs in by_keyword.items():
        waits.labels(keyword, "min").set(min(secs))
        waits.labels(keyword, "median").set(statistics.median(secs))
        waits.labels(keyword, "max").set(max(secs))
    Gauge("lab_build_last_push_timestamp_seconds", "When this build was pushed", registry=registry) \
        .set(now if now is not None else time.time())
    return registry


def push(doc, gateway=None, send=push_to_gateway):
    """Pushes the document's gauges; returns (gateway, job). Raises OSError when Pushgateway does not answer."""
    gateway = gateway or url()
    job = job_of(doc)
    send(gateway, job=job, registry=registry_for(doc), timeout=10)
    return gateway, job
