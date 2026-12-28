"""
Tests for stage 3 phase 3c's models: Isolation Forest with conformal p-values (UC1 layers 2 and 3), change points
(UC2) and root-cause ranking (UC3).

    .venv\\Scripts\\python.exe -m pytest ml\\tests\\test_models.py
"""

import numpy as np

from ml import changepoint, forest, rootcause
from ml.tests.helpers import doc, metrics

HOST = {"sampled": "x", "cpu_count": 8, "total_memory_mb": 16000, "memory_load_pct": 50}


def history(n, **kwargs):
    rng = np.random.default_rng(3)
    return [doc(b, jitter=0.5, metrics=metrics(e2e=0.35 + rng.normal(0, 0.02), bulk=0.18 + rng.normal(0, 0.01)),
                host={**HOST, "free_memory_mb": int(6000 + rng.normal(0, 200))}, **kwargs) for b in range(1, n + 1)]


def test_collecting_until_20_builds():
    result = forest.assess(doc(20), history(19))
    assert result["status"] == "collecting"
    assert "19 of 20" in result["text"]


def test_a_normal_build_is_normal_and_p_is_calibrated():
    past = history(24)
    result = forest.assess(past[-1], past[:-1])
    assert result["status"] == "normal", result
    assert result["p_value"] > forest.ALPHA
    assert result["p_value"] >= 1 / 24  # never below 1 / (n + 1)


def test_several_figures_a_little_off_together():
    target = doc(30, scale=1.6, metrics=metrics(e2e=0.6, bulk=0.3, lag=4),
                 host={**HOST, "free_memory_mb": 3000})
    result = forest.assess(target, history(24))
    assert result["status"] == "unusual", result
    assert result["p_value"] <= forest.ALPHA
    assert len(result["reasons"]) == 3


def test_the_same_data_gives_the_same_answer():
    past, target = history(22), doc(30, scale=1.3)
    assert forest.assess(target, past)["score"] == forest.assess(target, past)["score"]


def test_a_step_is_found_where_it_happened():
    rng = np.random.default_rng(1)
    for at in (6, 10, 13):
        values = list(3 + rng.normal(0, 0.15, at)) + list(6 + rng.normal(0, 0.15, 16 - at))
        found = changepoint.detect(values, "time")
        assert found["index"] == at
        assert found["probability"] >= changepoint.THRESHOLD
        assert found["worse"]


def test_no_change_and_small_changes_are_not_reported():
    rng = np.random.default_rng(2)
    assert changepoint.detect(list(3 + rng.normal(0, 0.15, 16)), "time") is None
    # a clear step, but only 0.5 s: below a test time's real difference (2 s)
    assert changepoint.detect([3.0] * 8 + [3.5] * 8, "time") is None
    assert changepoint.detect([3.0] * 3 + [9.0] * 2, "time") is None  # too few builds


def test_assess_names_the_build_and_the_series():
    docs = [doc(b, scale=1 if b < 9 else 3) for b in range(1, 15)]
    changes = changepoint.assess(docs, root=".")["changes"]
    found = {c["feature"]: c for c in changes}
    assert found["test_s:SCRUM-59"]["since_build"] == "9"
    assert "since build 9" in found["test_s:SCRUM-59"]["text"]


def test_suspects_touching_the_component_come_first():
    commits = [("a1", "docs", ["README.md"]), ("b2", "consumer fix", ["kafka-pipeline/consumer-java/x.java"])]
    assert [s["commit"] for s in changepoint.suspects(commits, "consumer")] == ["b2", "a1"]


def test_component_of_a_series():
    assert changepoint.component("bulk_p95_s") == "elasticsearch"
    assert changepoint.component("wait_max_s:Wait For Kafka Messages In Elasticsearch") == "consumer"
    assert changepoint.component("test_s:SCRUM-1") == "tests"


def test_ranking():
    past = history(8)
    es = rootcause.assess(doc(9, scale=3, metrics=metrics(e2e=3, bulk=3.0, lag=5),
                              host={**HOST, "free_memory_mb": 6000}), past)
    assert es["ranking"][0]["component"] == "elasticsearch"
    host = rootcause.assess(doc(9, scale=3, metrics=metrics(e2e=3, bulk=1.5, lag=5),
                                host={**HOST, "free_memory_mb": 400}), past)
    assert host["ranking"][0]["component"] == "host"
    assert "runner" not in [r["component"] for r in host["ranking"]]
    assert "1. host" in host["text"]


def test_evaluate_prefers_the_baseline_unless_pagerank_beats_it():
    a = {"ranking": [{"component": "host"}, {"component": "consumer"}],
         "baseline": [{"component": "consumer"}, {"component": "host"}]}
    assert rootcause.evaluate([(a, "host")])["use"] == "pagerank"
    assert rootcause.evaluate([(a, "consumer")])["use"] == "baseline"
    assert rootcause.evaluate([(a, "kafka")])["use"] == "baseline"  # a tie: the simpler one


def test_collecting():
    assert rootcause.assess(doc(3), history(2))["status"] == "collecting"

