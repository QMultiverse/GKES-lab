"""
Tests for stage 3 phase 3f: sharing the insights (HTML, Xray section, Grafana gauges), the review list and the
full evaluation.

    .venv\\Scripts\\python.exe -m pytest ml\\tests\\test_sharing.py
"""

import json

import pytest

from ml import evaluate, insights, review, share
from ml.dataset import Dataset, record
from ml.tests.helpers import doc


def history(n=8, job="lab-all"):
    docs = []
    for b in range(1, n + 1):
        d = doc(b, job=job, jitter=0.5)
        d["build"]["build_time"] = f"2026-12-{b:02d}T10:00:00Z"
        docs.append(d)
    return docs


def an_insight(docs):
    records = [record(d, f"evidence/lab-all/2026/12/{i + 1:02d}/e{i}.zip", f"{i:064d}") for i, d in enumerate(docs)]
    return insights.for_build(Dataset("lab-all").extended(records)[0])

@pytest.fixture(scope="module")
def insight():
    return json.loads(json.dumps(an_insight(history())))  # as read back from the JSON file

def test_html_is_escaped_and_complete(insight):
    insight = json.loads(json.dumps(insight))
    insight["commit"] = "<script>alert(1)</script>"
    page = share.html(insight)
    assert page.startswith("<!DOCTYPE html>")
    assert "<script>" not in page
    assert "build health" in page
    assert "Advisory only" in page

def test_xray_section_is_a_document_with_the_headline(insight):
    body = share.xray(insight, "http://127.0.0.1:8090/job/lab-all/9/")
    assert body["type"] == "doc"
    assert body["content"][0]["content"][0]["text"] == "ML insights"
    assert body["content"][1]["content"][0]["text"] == insights.headline(insight)
    assert "job/lab-all/9/artifact/results/all/ml-insights.html" in json.dumps(body)
    assert body["content"][2]["type"] == "bulletList"

def test_gauges(insight):
    from prometheus_client import generate_latest
    text = generate_latest(share.registry_for(insight)).decode()
    assert 'lab_ml_build_info{build="8"' in text
    assert "lab_ml_health_unusual 0.0" in text
    assert 'lab_ml_runtime_seconds{processes="4",which="median"}' in text

def test_push_uses_its_own_group(insight):
    sent = {}
    share.push(insight, "http://gateway:9091", send=lambda gateway, **kw: sent.update(gateway=gateway, **kw))
    assert (sent["job"], sent["grouping_key"]) == ("lab-all", {"source": "ml"})


def test_items_leave_out_what_was_decided(insight):
    docs = [doc(b, statuses={"SCRUM-56": "FAIL"} if b % 2 else {}) for b in range(1, 9)]
    pairs = [{"candidate": "SCRUM-1", "candidate_name": "a", "partner": "SCRUM-2", "partner_name": "b",
              "similarity": 0.7, "contained": 0.8}]
    reviews = [{"kind": "redundant", "item": "SCRUM-2", "partner": "SCRUM-1", "decision": "keep"}]
    rows = review.items(docs, pairs, reviews=reviews)
    assert [(r["kind"], r["item"]) for r in rows] == [("flaky", "SCRUM-56")]
    assert review.items(docs, pairs, reviews=[])[1]["partner"] == "SCRUM-2"
    assert review.to_csv(rows).startswith("date,kind,item,partner,decision,reason\n")

def test_timeouts_far_above_the_proposal(insight):
    rows = review.items([doc(b, wait=2.0) for b in range(1, 4)], current_timeouts={
        "Wait For Kafka Messages In Elasticsearch": 60}, reviews=[])
    assert [r["kind"] for r in rows] == ["timeout"]  # proposal 10 s, timeout 60 s

def test_low_value_tests_only_after_enough_mutants():
    def matrix(n):
        return {"mutants": [f"m{i}" for i in range(n)], "survivors": [],
                "value": [{"key": "SCRUM-9", "name": "t", "kills": 0}], "same_behaviour": []}
    assert review.items([], mutation_result=matrix(2), reviews=[]) == []
    assert [r["item"] for r in review.items([], mutation_result=matrix(12), reviews=[])] == ["SCRUM-9"]

def test_current_timeouts_from_the_libraries(tmp_path):
    (tmp_path / "Lib.py").write_text("class L:\n    def wait_for_thing(self, x, timeout=45):\n"
                                          "        pass\n", encoding="utf-8")
    assert review.current_timeouts(tmp_path) == {"Wait For Thing": 45}
    assert "Wait For Dead Letter Message" in review.current_timeouts()


def test_chaos_builds_are_judged_against_the_baseline_job():
    normal = history(10)
    chaos = []
    for b, scale in ((1, 6.0), (2, 1.0)):
        d = doc(b, job="lab-chaos", scale=scale, fault="es-pause:30")
        d["build"]["build_time"] = f"2026-12-2{b}T10:00:00Z"
        chaos.append(d)
    result = evaluate.run(chaos, normal)
    assert result["data"]["kinds"] == {"normal": 10, "chaos": 2}
    assert result["uc1"]["by_scenario"]["es-pause"]["builds"] == 2
    assert result["uc1"]["by_scenario"]["es-pause"]["detected"] >= 1  # the 6x slower one
    assert not result["uc1"]["enough"]
    assert result["uc3"]["cases"] == 2
    document = evaluate.markdown(result, "2026-12-26T00:00:00Z", "abcdef1234")
    assert "## UC1 build health" in document
    assert "too few to claim" in document
    assert len(evaluate.model_cards(result)) == 9
