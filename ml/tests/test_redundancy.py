"""
Tests for stage 3 phase 3b: redundant tests by what they say (UC5, signal 1).

    .venv\\Scripts\\python.exe -m unittest discover -s ml\\tests -t .
"""

import subprocess

import pytest

from ml import redundancy
from ml.__main__ import main

SUITE = """*** Settings ***
Resource    ../keywords/lab.robot

*** Test Cases ***
TC001: Search Employees By Department
    [Documentation]    Search the Engineering department and check the employees returned
    [Tags]    SCRUM-1    search
    ${found}=    Find Department Employees    Engineering
    ${count}=    Get Length    ${found}
    Should Be True    ${count} >= 2    msg=Expected at least 2 employees

TC002: Search Employees In Several Departments
    [Documentation]    Search the Engineering and Sales departments and check the employees returned
    [Tags]    SCRUM-2    search
    FOR    ${department}    IN    Engineering    Sales
        ${found}=    Find Department Employees    ${department}
    END
    Log    done

TC003: Delete Employee
    [Documentation]    Delete an employee and check it is gone
    [Tags]    SCRUM-3    delete
    Remove Employee Record    E999
    Employee Should Not Exist    E999

TC004: Stream All Employees
    [Documentation]    Stream every employee from the server
    [Tags]    SCRUM-4    streaming
    Stream Employees From Server
"""

KEYWORDS = """*** Keywords ***
Find Department Employees
    [Arguments]    ${department}
    ${result}=    Query Department Index    ${department}
    RETURN    ${result}
"""


def write_suites(root):
    (root / "grpc-service" / "tests").mkdir(parents=True)
    (root / "grpc-service" / "keywords").mkdir(parents=True)
    (root / "grpc-service" / "tests" / "lab_tests.robot").write_text(SUITE, encoding="utf-8")
    (root / "grpc-service" / "keywords" / "lab.robot").write_text(KEYWORDS, encoding="utf-8")

@pytest.fixture
def tests(tmp_path):
    write_suites(tmp_path)
    return {t.key: t for t in redundancy.robot_tests(tmp_path)}

def test_tests_are_read_with_robots_parser(tests):
    assert sorted(tests) == ["SCRUM-1", "SCRUM-2", "SCRUM-3", "SCRUM-4"]
    first = tests["SCRUM-1"]
    assert first.suite == "gRPC service"
    assert first.tags == ["search"]                      # the Xray key is the identity, not a word
    assert first.steps == ["Find Department Employees"]  # Get Length, Should Be True: plumbing
    assert first.expanded == ["Query Department Index"]  # one level into the lab's keywords
    assert "Engineering" in first.arguments
    assert tests["SCRUM-2"].steps == ["Find Department Employees"]  # inside FOR too

def test_words():
    assert (redundancy.words("Verify StreamEmployees for dept_id 42 a") ==
            ["stream", "employees", "dept", "id"])

def test_the_alike_pair_is_a_candidate_with_the_narrower_test_first(tests):
    result = redundancy.candidates(list(tests.values()), threshold=0.3, reviews=[])
    pairs = [(p["candidate"], p["partner"]) for p in result["pairs"]]
    assert len(pairs) == 1, result["pairs"]
    assert set(pairs[0]) == {"SCRUM-1", "SCRUM-2"}
    assert result["clusters"] == [["SCRUM-1", "SCRUM-2"]]
    assert "1 pair at least" in redundancy.lines_candidates(result)[0]

def test_a_pair_people_kept_is_not_proposed_again(tests):
    keep = [{"kind": "redundant", "item": "SCRUM-2", "partner": "SCRUM-1", "decision": "keep"}]
    assert redundancy.candidates(list(tests.values()), threshold=0.3, reviews=keep)["pairs"] == []

def test_scoring_a_review(tests):
    result = redundancy.score_review(list(tests.values()), removed=["SCRUM-2", "SCRUM-77"])
    assert result["removed"] == ["SCRUM-2"]  # only removed tests that were there
    directional = result["results"]["directional"]
    assert directional["found_in_top"]["SCRUM-2"] >= 2
    assert "name overlap (baseline)" in result["results"]
    assert any("average precision" in line for line in redundancy.lines_score(result))


def test_precision_recall_and_target():
    ranked = [(k, 1 - i / 10, "x") for i, k in enumerate(["a", "r1", "r2", "b", "r3", "c", "d", "e"])]
    result = redundancy.evaluate(ranked, ["r1", "r2", "r3", "r4"], target_recall=3, target_precision=0.5)
    assert result["at"][5] == {"k": 5, "score": 0.6, "found": 3, "precision": 0.6, "recall": 0.75}

    expected = (1 / 2 + 2 / 3 + 3 / 5) / 4
    assert result["average_precision"] == pytest.approx(expected, abs=5e-4)

    assert result["target"]["met"]
    assert result["target"]["where"]["k"] == 5
    assert result["found_in_top"] == {"r1": 2, "r2": 3, "r3": 5}
    assert result["chance_precision"] == 0.5

def test_the_narrower_test_keeps_its_score():
    import numpy as np
    similarity = np.array([[0, 0.8], [0.8, 0]])
    containment = np.array([[0, 0.9], [0.45, 0]])  # test 0 is mostly inside test 1
    scores = redundancy.directional(similarity, containment)
    assert scores[0, 1] == pytest.approx(0.8)
    assert scores[1, 0] == pytest.approx(0.4)


def _git_has(revision):
    try:
        return subprocess.run(["git", "cat-file", "-e", revision], cwd=redundancy.ROOT, capture_output=True,
                              timeout=10).returncode == 0
    except OSError:
        return False


def test_the_tests_before_the_review(tests):
    tests = redundancy.tests_at("3c6e83e^")
    assert len(tests) == 64
    assert {"SCRUM-27", "SCRUM-70"} <= {t.key for t in tests}

def test_the_command(capsys):
    assert main(["redundant", "--at", "3c6e83e^", "--score"]) == 0
    assert "scored against the 8 tests review removed" in capsys.readouterr().out


