"""
Each build and each test as numbers (feature engineering, design section 6), and which earlier builds a build may
be compared with: the same job and Pabot setting, after the same reset point, with no fault or mutant switched on
and no incident label. A feature's kind says how big a change must be before it is real, and which way is bad.
"""

import statistics

from ml import baselines
from ml.dataset import build_number

# kind: (smallest real difference, ratio to the median that counts, the bad direction, smallest spread, unit)
KINDS = {
    "time":    (2.0, 1.5, "up", 0.1, "s"),      # a suite, a test, the whole run
    "wait":    (1.0, 1.5, "up", 0.05, "s"),     # the pipeline's delivery times
    "latency": (0.1, 1.5, "up", 0.005, "s"),    # service percentiles
    "count":   (2, 1.5, "up", 0.5, ""),         # failures, retries, dead letters, lag
    "share":   (0.05, 1.5, "up", 0.005, ""),    # a fraction, e.g. calls not OK
    "memory":  (1024, 0.5, "down", 50, "MB"),   # the PC's free memory: low is bad
}

SERVICE = {
    "grpc_p95_s": ("latency", "gRPC call p95"),
    "bulk_p95_s": ("latency", "Elasticsearch bulk write p95"),
    "end_to_end_p95_s": ("latency", "Kafka to indexed p95"),
    "consumer_lag_max": ("count", "largest consumer lag"),
}


def kind(name):
    """The kind of a feature, from its name."""
    head = name.split(":", 1)[0]
    if head in SERVICE:
        return SERVICE[head][0]
    return {"total_s": "time", "suite_s": "time", "test_s": "time", "wait_median_s": "wait", "wait_max_s": "wait",
            "failed": "count", "skipped": "count", "retries": "count", "dead_letters": "count",
            "not_indexed": "count", "grpc_error_share": "share", "free_memory_mb": "memory"}.get(head, "count")


def label(name):
    """A feature's name for people."""
    head, _, tail = name.partition(":")
    if head in SERVICE:
        return SERVICE[head][1]
    return {"total_s": "whole run", "suite_s": f"{tail} suite", "test_s": tail,
            "wait_median_s": f"{tail} (median)", "wait_max_s": f"{tail} (slowest)", "failed": "failed tests",
            "skipped": "skipped tests", "retries": "extra polls in waits", "dead_letters": "dead letters",
            "not_indexed": "records read but not indexed", "grpc_error_share": "gRPC calls not OK",
            "free_memory_mb": "free memory at the start"}.get(head, name)


def test_key(test):
    """A test's identity across builds: its Xray key, or its suite and name."""
    return test.get("xray_key") or f"{test['suite']}/{test['test_name']}"


def build_features(doc):
    """{feature: value} for one build; a feature with no value (e.g. no Prometheus) is left out."""
    b = doc["build"]
    f = {"total_s": b["elapsed_s"], "failed": b["failed"], "skipped": b["skipped"]}
    for suite, seconds in b.get("suite_elapsed", {}).items():
        f[f"suite_s:{suite}"] = seconds
    f["retries"] = sum(max(0, w["polls"] - 1) for w in doc["waits"])
    by_keyword = {}
    for w in doc["waits"]:
        if w["status"] == "PASS":
            by_keyword.setdefault(w["keyword"], []).append(w["elapsed_s"])
    for keyword, seconds in by_keyword.items():
        f[f"wait_median_s:{keyword}"] = statistics.median(seconds)
        f[f"wait_max_s:{keyword}"] = max(seconds)
    m = b.get("service_metrics")
    if m:
        for key in SERVICE:
            if m.get(key) is not None:
                f[key] = m[key]
        f["dead_letters"] = sum(m.get("dead_letters", {}).values())
        if m.get("grpc_calls"):
            f["grpc_error_share"] = round((m.get("grpc_errors") or 0) / m["grpc_calls"], 4)
        if m.get("consumer_records") is not None and m.get("consumer_indexed") is not None:
            f["not_indexed"] = max(0, m["consumer_records"] - m["consumer_indexed"])
    host = b.get("host")
    if host and host.get("free_memory_mb") is not None:
        f["free_memory_mb"] = host["free_memory_mb"]
    return f


def test_times(doc):
    """{test key: seconds} for the tests that passed (a failed test's time says how it failed, not how fast)."""
    return {test_key(t): t["elapsed_s"] for t in doc["tests"] if t["status"] == "PASS"}


def is_normal(doc, labelled=None):
    """False for builds with a fault or mutant switched on, or labelled as an incident: never a baseline."""
    b = doc["build"]
    labelled = baselines.labels() if labelled is None else labelled
    return not (b.get("fault_injection") or b.get("mutant") or (b["job"], str(b["build"])) in labelled)


def group(doc):
    """What a build is compared within: job, Pabot setting, reset segment."""
    b = doc["build"]
    return b["job"], b.get("parallel_tests"), baselines.segment(b["job"], build_number(doc))


def comparable(docs, target, labelled=None):
    """The normal builds before target in target's group, oldest first."""
    labelled = baselines.labels() if labelled is None else labelled
    key, number = group(target), build_number(target)
    return [d for d in docs
            if build_number(d) < number and group(d) == key and is_normal(d, labelled)]
