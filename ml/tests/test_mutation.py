"""
Tests for stage 3 phase 3d: the kill matrix, same-behaviour tests, set cover, test value and order (UC5, UC6).

    .venv\\Scripts\\python.exe -m unittest discover -s ml\\tests -t .
"""

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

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


class KillMatrixTest(unittest.TestCase):
    def setUp(self):
        self.result = mutation.analyse(runs(), mutants=MUTANTS)

    def test_kills_score_and_survivors(self):
        kills = {t["key"]: t["kills"] for t in self.result["tests"]}
        self.assertEqual(kills, {"T1": ["m1", "m2"], "T2": ["m1", "m2"], "T3": ["m3"], "T4": []})
        self.assertEqual(self.result["failing_in_baseline"], ["T5"])  # never counted as killing
        self.assertEqual(self.result["killed"], ["m1", "m2", "m3"])
        self.assertEqual(self.result["score"], 0.75)
        self.assertEqual(self.result["survivors"], [{"id": "m4", "description": "bug m4"}])

    def test_same_behaviour_and_set_cover(self):
        self.assertEqual([(p["a"], p["b"], p["jaccard"]) for p in self.result["same_behaviour"]],
                         [("T1", "T2", 1.0)])
        cover = self.result["set_cover"]
        self.assertEqual(cover["tests"], ["T1", "T3"])  # T1 is cheaper than T2 for the same mutants
        self.assertEqual((cover["seconds"], cover["all_seconds"]), (3.0, 11.5))

    def test_value(self):
        top = self.result["value"][0]
        self.assertEqual((top["key"], top["only_it"]), ("T3", ["m3"]))  # the only test that kills m3

    def test_orders(self):
        o = self.result["orders"]
        self.assertEqual(o["mutants"], 3)
        self.assertEqual(o["order"][:2], ["T3", "T1"])  # most new mutants per second
        # today: T1 first catches m1 and m2 at once; T3 is third
        self.assertAlmostEqual(o["today"], ((1 - 1 / 4 + 1 / 8) * 2 + (1 - 3 / 4 + 1 / 8)) / 3, places=3)
        self.assertTrue(0 < o["random"] < 1)

    def test_text_pairs_are_judged_by_behaviour(self):
        judged = mutation.with_text(self.result, [{"candidate": "T2", "partner": "T1"},
                                                  {"candidate": "T3", "partner": "T1"},
                                                  {"candidate": "T4", "partner": "T9"}])
        self.assertEqual([j["verdict"].split(":")[0] for j in judged], ["strong", "cleared", "unknown"])

    def test_lines(self):
        text = "\n".join(mutation.lines(self.result))
        self.assertIn("3 of 4 mutants killed (75%)", text)
        self.assertIn("survived: m4", text)
        self.assertIn("set cover: 2 tests", text)

    def test_a_baseline_is_needed(self):
        with self.assertRaisesRegex(ValueError, "baseline"):
            mutation.kill_matrix({"m1": run({"T1": "PASS"})}, MUTANTS)

    def test_the_list_has_18_mutants(self):
        listed = mutation.mutant_list()
        self.assertEqual(len(listed), 18)
        self.assertEqual({m["component"] for m in listed.values()}, {"grpc", "consumer"})


SUITE = """*** Test Cases ***
Checks Search
    [Tags]    SCRUM-1
    Should Be Equal    %{LAB_TEST_MUTANT}    none

Checks Nothing
    [Tags]    SCRUM-2
    No Operation
"""


class ReadRunsTest(unittest.TestCase):
    @staticmethod
    def robot_run(suite, out, mutant):
        """Runs the suite with LAB_TEST_MUTANT set to mutant: Checks Search fails unless it is none."""
        os.environ["LAB_TEST_MUTANT"] = mutant
        try:
            robot.run(str(suite), outputdir=str(out), log=None, report=None, stdout=io.StringIO(),
                      stderr=io.StringIO(), console="none")
        finally:
            del os.environ["LAB_TEST_MUTANT"]

    def test_real_output_files(self):
        with tempfile.TemporaryDirectory() as folder:
            suite = Path(folder) / "s.robot"
            suite.write_text(SUITE, encoding="utf-8")
            for mutant in ("none", "m1"):
                self.robot_run(suite, Path(folder) / "mutation" / mutant, mutant)
            runs = mutation.read_runs(Path(folder) / "mutation")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["mutation", "--results", str(Path(folder) / "mutation"),
                                       "--json", str(Path(folder) / "k.json")]), 0)
            saved = json.loads((Path(folder) / "k.json").read_text(encoding="utf-8"))
        self.assertEqual([t["key"] for t in runs["none"]], ["SCRUM-1", "SCRUM-2"])
        self.assertEqual(mutation.kill_matrix(runs, {})["killed"], ["m1"])
        self.assertIn("1 of 1 mutants killed", out.getvalue())
        self.assertEqual(saved["score"], 1.0)


if __name__ == "__main__":
    unittest.main()
