"""Synthetic telemetry documents for the ML tests: builds whose numbers are chosen, so results are known."""

import copy
import hashlib

TESTS = [("SCRUM-56", "Kafka pipeline", "TC001: Verify Kafka Connection", 1.0),
         ("SCRUM-59", "Kafka pipeline", "TC004: Verify Message In Elasticsearch", 3.0),
         ("SCRUM-20", "gRPC service", "TC001: Get Employee", 0.5)]


def doc(build, commit=None, job="lab-all", parallel=4, scale=1.0, statuses=None, metrics=None, host=None,
        fault=None, mutant=None, wait=2.0, polls=1, jitter=0.0):
    """A schema 2 telemetry document. scale multiplies every time; statuses: {key: status}."""
    statuses = statuses or {}
    tests, waits = [], []
    for i, (key, suite, name, seconds) in enumerate(TESTS):
        status = statuses.get(key, "PASS")
        tests.append({"suite": suite, "test_id": f"s1-t{i}", "test_name": name, "xray_key": key, "tags": [],
                      "status": status, "started": "2026-12-26T10:00:00.000Z",
                      "elapsed_s": round(seconds * scale + jitter * ((build * 7 + i) % 5 - 2) / 10, 3),
                      "failure": "Timed out" if status == "FAIL" else None})
    waits.append({"test_id": "s1-t1", "xray_key": "SCRUM-59", "keyword": "Wait For Kafka Messages In Elasticsearch",
                  "parent_keyword": "Verify", "elapsed_s": round(wait * scale + jitter * (build % 3 - 1) / 10, 3),
                  "polls": polls, "status": "PASS"})
    total = sum(t["elapsed_s"] for t in tests)
    return {
        "schema_version": 2,
        "source": {"output_xml": "all/output.xml", "sha256": hashlib.sha256(str(build).encode()).hexdigest()},
        "build": {"job": job, "build": str(build), "commit": commit or f"c{build:06d}", "environment": "squad",
                  "test_plan": "Regression", "build_time": "", "started": "2026-12-26T10:00:00.000Z",
                  "passed": sum(t["status"] == "PASS" for t in tests),
                  "failed": sum(t["status"] == "FAIL" for t in tests),
                  "skipped": sum(t["status"] == "SKIP" for t in tests), "elapsed_s": round(total, 3),
                  "suite_elapsed": {"Kafka pipeline": round(4 * scale, 3), "gRPC service": round(0.5 * scale, 3)},
                  "parallel_tests": parallel, "xray_test_execution": None, "robot_version": "7.5.1",
                  "service_metrics": copy.deepcopy(metrics), "fault_injection": fault, "mutant": mutant,
                  "host": copy.deepcopy(host)},
        "tests": tests, "waits": waits,
    }


def metrics(e2e=0.35, bulk=0.18, lag=1, letters=None, by_method=None):
    return {"window_s": 300, "grpc_calls": 40, "grpc_errors": 4, "grpc_p95_s": 0.02, "consumer_records": 80,
            "consumer_indexed": 76, "dead_letters": letters if letters is not None else {"unsigned": 1},
            "consumer_lag_max": lag, "bulk_p95_s": bulk, "end_to_end_p95_s": e2e, "es_status": "yellow",
            "targets_down": [], **({"grpc_by_method": by_method} if by_method is not None else {})}
