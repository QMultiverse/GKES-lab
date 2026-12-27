"""
Tests for stage 3 phase 3b: redundant tests by what they say (UC5, signal 1).

    .venv\\Scripts\\python.exe -m unittest discover -s ml\\tests -t .
"""

import contextlib
import io
import subprocess
import tempfile
import unittest
from pathlib import Path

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


class ParseTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        write_suites(self.root)
        self.tests = {t.key: t for t in redundancy.robot_tests(self.root)}

    def tearDown(self):
        self.folder.cleanup()

    def test_tests_are_read_with_robots_parser(self):
        self.assertEqual(sorted(self.tests), ["SCRUM-1", "SCRUM-2", "SCRUM-3", "SCRUM-4"])
        first = self.tests["SCRUM-1"]
        self.assertEqual(first.suite, "gRPC service")
        self.assertEqual(first.tags, ["search"])                      # the Xray key is the identity, not a word
        self.assertEqual(first.steps, ["Find Department Employees"])  # Get Length, Should Be True: plumbing
        self.assertEqual(first.expanded, ["Query Department Index"])  # one level into the lab's keywords
        self.assertIn("Engineering", first.arguments)
        self.assertEqual(self.tests["SCRUM-2"].steps, ["Find Department Employees"])  # inside FOR too

    def test_words(self):
        self.assertEqual(redundancy.words("Verify StreamEmployees for dept_id 42 a"),
                         ["stream", "employees", "dept", "id"])

    def test_the_alike_pair_is_a_candidate_with_the_narrower_test_first(self):
        result = redundancy.candidates(list(self.tests.values()), threshold=0.3, reviews=[])
        pairs = [(p["candidate"], p["partner"]) for p in result["pairs"]]
        self.assertEqual(len(pairs), 1, result["pairs"])
        self.assertEqual(set(pairs[0]), {"SCRUM-1", "SCRUM-2"})
        self.assertEqual(result["clusters"], [["SCRUM-1", "SCRUM-2"]])
        self.assertIn("1 pair at least", redundancy.lines_candidates(result)[0])

    def test_a_pair_people_kept_is_not_proposed_again(self):
        keep = [{"kind": "redundant", "item": "SCRUM-2", "partner": "SCRUM-1", "decision": "keep"}]
        self.assertEqual(redundancy.candidates(list(self.tests.values()), threshold=0.3, reviews=keep)["pairs"], [])

    def test_scoring_a_review(self):
        result = redundancy.score_review(list(self.tests.values()), removed=["SCRUM-2", "SCRUM-77"])
        self.assertEqual(result["removed"], ["SCRUM-2"])  # only removed tests that were there
        directional = result["results"]["directional"]
        self.assertLessEqual(directional["found_in_top"]["SCRUM-2"], 2)
        self.assertIn("name overlap (baseline)", result["results"])
        self.assertTrue(any("average precision" in line for line in redundancy.lines_score(result)))


class EvaluateTest(unittest.TestCase):
    def test_precision_recall_and_target(self):
        ranked = [(k, 1 - i / 10, "x") for i, k in enumerate(["a", "r1", "r2", "b", "r3", "c", "d", "e"])]
        result = redundancy.evaluate(ranked, ["r1", "r2", "r3", "r4"], target_recall=3, target_precision=0.5)
        self.assertEqual(result["at"][5], {"k": 5, "score": 0.6, "found": 3, "precision": 0.6, "recall": 0.75})
        self.assertAlmostEqual(result["average_precision"], (1 / 2 + 2 / 3 + 3 / 5) / 4, places=3)
        self.assertTrue(result["target"]["met"])
        self.assertEqual(result["target"]["where"]["k"], 5)
        self.assertEqual(result["found_in_top"], {"r1": 2, "r2": 3, "r3": 5})
        self.assertEqual(result["chance_precision"], 0.5)

    def test_the_narrower_test_keeps_its_score(self):
        import numpy as np
        similarity = np.array([[0, 0.8], [0.8, 0]])
        containment = np.array([[0, 0.9], [0.45, 0]])  # test 0 is mostly inside test 1
        scores = redundancy.directional(similarity, containment)
        self.assertAlmostEqual(scores[0, 1], 0.8)
        self.assertAlmostEqual(scores[1, 0], 0.4)


def _git_has(revision):
    try:
        return subprocess.run(["git", "cat-file", "-e", revision], cwd=redundancy.ROOT, capture_output=True,
                              timeout=10).returncode == 0
    except OSError:
        return False


@unittest.skipUnless(_git_has("3c6e83e^"), "needs the repository's history")
class RepositoryTest(unittest.TestCase):
    def test_the_tests_before_the_review(self):
        tests = redundancy.tests_at("3c6e83e^")
        self.assertEqual(len(tests), 64)
        self.assertTrue({"SCRUM-27", "SCRUM-70"} <= {t.key for t in tests})

    def test_the_command(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["redundant", "--at", "3c6e83e^", "--score"]), 0)
        self.assertIn("scored against the 8 tests review removed", out.getvalue())


if __name__ == "__main__":
    unittest.main()
