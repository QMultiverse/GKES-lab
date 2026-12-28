"""
Tests for stage 3 phase 3d: the kill matrix, same-behaviour tests, set cover, test value and order (UC5, UC6).

    .venv\\Scripts\\python.exe -m pytest ml\\tests\\test_mutation.py
"""

import io
import json
import os
import pytest
import robot

from ml import mutation
from ml.__main__ import main

MUTANTS = {m: {"id": m, "description": f"bug {m}"} for m in ("m1", "m2", "m3", "m4")}


def run(statuses, times=None):
    """A run: [{key, name, suite, status, elapsed_s}] from {key: status}."""
    times = times or {}
    return [{"key": k, "name": f"test {k}", "suite": "S", "status": s, "elapsed_s": times.get(k, 1.0)}
            for k, s in statuses.items()]


def runs():
    # T1 kills m1, m2; T2 kills m1, m2 (same behaviour as T1); T3 kills m3; T4 kills nothing; T5 fails always;
    # m4 survives
    base = {"T1": "PASS", "T2": "PASS", "T3": "PASS", "T4": "PASS", "T5": "FAIL"}
    return {
        "none": run(base, {"T1": 2.0, "T2": 8.0, "T3": 1.0, "T4": 0.5}),
        "m1": run({**base, "T1": "FAIL", "T2": "FAIL"}),
        "m2": run({**base, "T1": "FAIL", "T2": "FAIL"}),
        "m3": run({**base, "T3": "FAIL"}),
        "m4": run(base),
    }


@pytest.fixture()
def result():
    return mutation.analyse(runs(), mutants=MUTANTS)

def test_kills_score_and_survivors(result):
    kills = {t["key"]: t["kills"] for t in result["tests"]}
    assert kills == {"T1": ["m1", "m2"], "T2": ["m1", "m2"], "T3": ["m3"], "T4": []}
    assert result["failing_in_baseline"] == ["T5"]  # never counted as killing
    assert result["killed"] == ["m1", "m2", "m3"]
    assert result["score"] == 0.75
    assert result["survivors"] == [{"id": "m4", "description": "bug m4"}]

def test_same_behaviour_and_set_cover(result):
    assert [(p["a"], p["b"], p["jaccard"]) for p in result["same_behaviour"]] == [("T1", "T2", 1.0)]
    cover = result["set_cover"]
    assert cover["tests"] == ["T1", "T3"]  # T1 is cheaper than T2 for the same mutants
    assert (cover["seconds"], cover["all_seconds"]) == (3.0, 11.5)

def test_value(result):
    top = result["value"][0]
    assert (top["key"], top["only_it"]) == ("T3", ["m3"])  # the only test that kills m3

def test_orders(result):
    o = result["orders"]
    assert o["mutants"] == 3
    assert o["order"][:2] == ["T3", "T1"]  # most new mutants per second
    # today: T1 first catches m1 and m2 at once; T3 is third
    expected = ((1 - 1 / 4 + 1 / 8) * 2 + (1 - 3 / 4 + 1 / 8)) / 3
    assert o["today"] == pytest.approx(expected, abs=5e-4)
    assert 0 < o["random"] < 1

def test_text_pairs_are_judged_by_behaviour(result):
    judged = mutation.with_text(result, [{"candidate": "T2", "partner": "T1"},
                                              {"candidate": "T3", "partner": "T1"},
                                              {"candidate": "T4", "partner": "T9"}])
    assert [j["verdict"].split(":")[0] for j in judged] == ["strong", "cleared", "unknown"]

def test_lines(result):
    text = "\n".join(mutation.lines(result))
    assert "3 of 4 mutants killed (75%)" in text
    assert "survived: m4" in text
    assert "set cover: 2 tests" in text

def test_a_baseline_is_needed():
    with pytest.raises(ValueError, match="baseline"):
        mutation.kill_matrix({"m1": run({"T1": "PASS"})}, MUTANTS)

def test_the_list_has_18_mutants():
    listed = mutation.mutant_list()
    assert len(listed) == 18
    assert {m["component"] for m in listed.values()} == {"grpc", "consumer"}


SUITE = """*** Test Cases ***
Checks Search
    [Tags]    SCRUM-1
    Should Be Equal    %{LAB_TEST_MUTANT}    none

Checks Nothing
    [Tags]    SCRUM-2
    No Operation
"""


def robot_run(suite, out, mutant):
    """Runs the suite with LAB_TEST_MUTANT set to mutant: Checks Search fails unless it is none."""
    os.environ["LAB_TEST_MUTANT"] = mutant
    try:
        robot.run(str(suite), outputdir=str(out), log=None, report=None, stdout=io.StringIO(),
                  stderr=io.StringIO(), console="none")
    finally:
        del os.environ["LAB_TEST_MUTANT"]

def test_real_output_files(tmp_path, capsys):
    suite = tmp_path / "s.robot"
    suite.write_text(SUITE, encoding="utf-8")
    for mutant in ("none", "m1"):
        robot_run(suite, tmp_path / "mutation" / mutant, mutant)
    runs = mutation.read_runs(tmp_path / "mutation")
    assert main(["mutation", "--results", str(tmp_path / "mutation"), "--json", str(tmp_path / "k.json")]) == 0
    saved = json.loads((tmp_path / "k.json").read_text(encoding="utf-8"))
    assert [t["key"] for t in runs["none"]] == ["SCRUM-1", "SCRUM-2"]
    assert mutation.kill_matrix(runs, {})["killed"] == ["m1"]
    assert "1 of 1 mutants killed" in capsys.readouterr().out
    assert saved["score"] == 1.0


