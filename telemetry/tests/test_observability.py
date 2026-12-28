"""
Tests for observability's part of the telemetry (stage 2): the run snapshot asked of Prometheus (stubbed here),
its contract rules, and the gauges pushed to Pushgateway.

    .venv\\Scripts\\python.exe -m pytest telemetry\\tests\\test_observability.py
"""

import copy
import json
from datetime import datetime, timezone
import pytest
from prometheus_client import generate_latest

from evidence import bundle
from telemetry import build, push, snapshot
from telemetry.__main__ import main
from telemetry.contract import TelemetryError, check
from telemetry.tests.test_telemetry import INFO, OUTPUT_XML

NOW = datetime(2026, 12, 26, 12, 3, 9, tzinfo=timezone.utc)
STARTED = "2026-12-26T12:00:00.000+00:00"

ANSWERS = {  # a fragment of each query -> its result: (labels, value), or (labels, [raw samples]) for a range
    "vector(1)": [({}, 1)],
    "elasticsearch_cluster_health_status": [({"color": "green"}, 1), ({"color": "yellow"}, 0),
                                            ({"color": "red"}, 0)],
    "grpc_server_handling_seconds_bucket": [({}, 0.00412)],
    'grpc_server_handled_total{grpc_code!="OK"}[': [({"grpc_code": "NOT_FOUND"}, [0, 4]),
                                                     ({"grpc_code": "INVALID_ARGUMENT"}, [0, 3, 5])],
    # two gRPC server processes in one run (the gRPC suite, then end to end): the drop is the restart
    "grpc_server_handled_total[": [({"grpc_method": "GetEmployee", "grpc_code": "OK"}, [0, 300, 330, 0, 50]),
                                   ({"grpc_method": "ListEmployees", "grpc_code": "OK"}, [0, 30]),
                                   ({"grpc_method": "ListEmployees", "grpc_code": "INTERNAL"}, [0, 2]),
                                   ({"grpc_method": "DeleteEmployee", "grpc_code": "OK"}, [0, 0])],
    "lab_consumer_records_total[": [({"topic": "employee-events"}, [0, 0, 236])],
    "lab_consumer_indexed_total[": [({}, [0, 120, 220])],
    "lab_consumer_dead_letters_total[": [({"reason": "bad-signature"}, [0, 1, 2]), ({"reason": "unsigned"}, [0, 1]),
                                        ({"reason": "expired"}, [0, 0]), ({"reason": "unknown-key"}, [0])],
    "kafka_consumergroup_lag_sum": [({}, 14)],
    "lab_consumer_bulk_seconds_bucket": [({}, 0.031)],
    "lab_consumer_end_to_end_seconds_bucket": [({}, float("nan"))],  # no samples: a quantile of nothing
    "max_over_time(up{": [({"job": "es-exporter"}, 0)],
}

@pytest.fixture()
def doc():
    return build.from_output_xml(OUTPUT_XML.encode("utf-8"), "all/output.xml", INFO, "SCRUM-130", 4)

def prometheus(promql, at):
    """A stub Prometheus: answers by the first fragment the query contains."""
    for fragment, rows in ANSWERS.items():
        if fragment in promql:
            return rows
    raise AssertionError(f"unexpected query {promql}")


def take():
    return snapshot.take(STARTED, NOW, ask=prometheus)

def test_the_snapshot_answers_each_question_over_the_run():
    metrics, note = take()
    assert note is None
    assert metrics == {
        "window_s": 189, "grpc_calls": 412, "grpc_errors": 9, "grpc_p95_s": 0.0041,
        "consumer_records": 236, "consumer_indexed": 220,
        "dead_letters": {"bad-signature": 2, "unsigned": 1}, "consumer_lag_max": 14,
        "bulk_p95_s": 0.031, "end_to_end_p95_s": None, "es_status": "green", "targets_down": ["es-exporter"],
        # only methods and codes that happened (DeleteEmployee stayed at 0)
        "grpc_by_method": {"GetEmployee": {"OK": 380}, "ListEmployees": {"OK": 30, "INTERNAL": 2}},
    }
    assert snapshot.problems(metrics) == []

def test_queries_cover_the_run_window_at_its_end():
    asked = []
    snapshot.take(STARTED, NOW, ask=lambda q, at: asked.append((q, at)) or prometheus(q, at))
    assert all(at == NOW.timestamp() for _, at in asked)
    assert all("[189s]" in q for q, _ in asked[1:]), asked

def test_counts_are_exact_across_restarts_and_start_from_zero():
    assert snapshot.counted([({}, [0, 300, 330, 0, 50])]) == 380
    assert snapshot.counted([({}, [7])]) == 0  # one sample, no starting 0: nothing seen to rise
    assert snapshot.counted_by([({"r": "a"}, [0, 2]), ({"r": "a"}, [1, 3]), ({"r": "b"}, [0, 1])], "r") == {"a": 4, "b": 1}

def test_a_service_that_never_reported_gives_null():
    def no_grpc(promql, at):
        return [] if "grpc_server_handled_total" in promql else prometheus(promql, at)
    metrics, _ = snapshot.take(STARTED, NOW, ask=no_grpc)
    assert metrics["grpc_calls"] is None
    assert metrics["grpc_errors"] is None

def test_a_short_run_still_looks_back_a_minute():
    assert snapshot.window_seconds("2026-12-26T12:03:00Z", NOW) == 60

def test_no_prometheus_means_null_with_the_reason():
    def down(promql, at):
        raise snapshot.Unreachable("Prometheus at http://127.0.0.1:9090 did not answer (refused)")
    metrics, note = snapshot.take(STARTED, NOW, ask=down)
    assert metrics is None
    assert "did not answer" in note

def test_the_real_query_reports_an_unreachable_prometheus(monkeypatch):
    monkeypatch.setenv("PROMETHEUS_URL", "http://127.0.0.1:9")
    with pytest.raises(snapshot.Unreachable, match="127.0.0.1:9 did not answer"):
        snapshot.query("vector(1)", timeout=2)

BROKEN = [
  (lambda m: m.pop("grpc_calls"), "grpc_calls is missing"),
  (lambda m: m.update(cpu=1), "cpu is not a known key"),
  (lambda m: m.update(consumer_lag_max=-1), "consumer_lag_max must be a number"),
  (lambda m: m.update(grpc_p95_s="fast"), "grpc_p95_s must be a number"),
  (lambda m: m.update(dead_letters={"unsigned": 1.5}), "dead_letters must map reasons"),
  (lambda m: m.update(es_status="blue"), "es_status must be"),
  (lambda m: m.update(targets_down="es-exporter"), "targets_down must be a list"),
  (lambda m: m.update(grpc_by_method={"GetEmployee": 3}), "grpc_by_method must map methods"),
]


@pytest.mark.parametrize("change, expected", BROKEN)
def test_contract_rules_for_service_metrics(change, expected, monkeypatch):
    good, _ = take()
    doc = build.from_output_xml(OUTPUT_XML.encode("utf-8"), "all/output.xml", INFO, "SCRUM-130", 4)
    monkeypatch.setenv("XRAY_PROJECT_KEY", "SCRUM")
    doc["build"]["service_metrics"] = good
    check(doc)
    broken = copy.deepcopy(good)
    change(broken)
    doc["build"]["service_metrics"] = broken
    with pytest.raises(TelemetryError, match=expected):
        check(doc)


def test_the_build_log_line():
    line = snapshot.describe(take()[0])
    assert "412 gRPC calls (9 not OK" in line
    assert "3 dead letters" in line
    assert "Kafka to indexed p95 -" in line
    assert "never reached: es-exporter" in line



def test_the_gauges_carry_the_build_its_tests_and_waits(doc):
    text = generate_latest(push.registry_for(doc, now=1767000000)).decode()
    b = doc["build"]
    assert f'lab_build_info{{build="{b["build"]}",commit="{b["commit"][:7]}"' in text
    assert 'lab_build_tests{status="passed"} 2.0' in text
    assert 'lab_build_tests{status="failed"} 1.0' in text
    assert 'lab_build_duration_seconds{suite="all"}' in text
    assert 'test="TC001: Delivered",xray_key="SCRUM-1"' in text
    assert 'lab_wait_seconds{keyword="Wait For Kafka Messages In Elasticsearch",stat="median"}' in text
    assert "lab_build_last_push_timestamp_seconds 1.767e+09" in text

def test_pushed_to_the_gateway_grouped_by_job(doc):
    sent = {}
    gateway, job = push.push(doc, "http://gw:9091",
                             send=lambda url, job, registry, timeout: sent.update(url=url, job=job))
    assert (gateway, job) == ("http://gw:9091", INFO["job"])
    assert sent == {"url": "http://gw:9091", "job": INFO["job"]}


def test_push_command_needs_the_telemetry_and_reports_a_missing_gateway(doc, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(bundle, "RESULTS", tmp_path)
    assert main(["push", "--suite", "all"]) == 1
    assert "run python -m telemetry build" in capsys.readouterr().err
    (tmp_path / "all").mkdir()
    (tmp_path / "all" / "telemetry.json").write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setenv("PUSHGATEWAY_URL", "http://127.0.0.1:9")
    monkeypatch.setenv("XRAY_PROJECT_KEY", "SCRUM")
    assert main(["push", "--suite", "all"]) == 1
    assert "Telemetry not pushed" in capsys.readouterr().err
