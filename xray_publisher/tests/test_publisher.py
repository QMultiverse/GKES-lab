"""
Tests for the Robot -> Xray publisher. A small Robot suite is run to produce a real output.xml, and a fake
Xray client records the calls, so nothing is sent anywhere.

    .venv\\Scripts\\python.exe -m unittest discover -s xray_publisher\\tests -t .
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import robot

from xray_publisher import __main__ as cli
from xray_publisher.publisher import Publisher, build_import_payload, dry_run
from xray_publisher.robot_results import read_output

SUITE = """\
*** Test Cases ***
Passing Test
    [Documentation]    Logs, loops and branches
    [Tags]    smoke    my tag
    [Setup]    Log    preparing
    ${items}=    Create List    a    b
    FOR    ${item}    IN    @{items}
        Log    item ${item}
    END
    IF    $items
        Log    has items
    ELSE
        Fail    no items
    END
    Log    done
    [Teardown]    Log    cleaning up

Failing Test
    Log    before
    Should Be Equal    1    2    msg=numbers differ
    Log    never reached

Tagged Test
    [Tags]    SCRUM-42
    No Operation
"""


class RobotFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        (cls.dir / "sample_tests.robot").write_text(SUITE, encoding="utf-8")
        with open(os.devnull, "w") as null:
            robot.run(str(cls.dir / "sample_tests.robot"), outputdir=str(cls.dir), log="NONE", report="NONE",
                      stdout=null, stderr=null)
        cls.output = cls.dir / "output.xml"
        cls.tests = read_output(cls.output)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)


class ReadOutputTests(RobotFixture):
    def test_steps_follow_the_top_level_keywords(self):
        passing = self.tests[0]
        actions = [s.action for s in passing.steps]
        self.assertEqual(actions, [
            "[Setup]    Log    preparing",
            "${items}=    Create List    a    b",
            "FOR    ${item}    IN    @{items}",
            "IF    $items",
            "Log    done",
            "[Teardown]    Log    cleaning up",
        ])
        self.assertEqual(passing.steps[2].data, "  Log    item ${item}")
        self.assertEqual(passing.steps[3].data, "  Log    has items\nELSE\n  Fail    no items")
        self.assertTrue(all(r.status == "PASSED" for r in passing.step_results))
        self.assertEqual(passing.status, "PASSED")

    def test_failure_is_recorded_on_the_failing_step(self):
        failing = self.tests[1]
        self.assertEqual(failing.status, "FAILED")
        self.assertEqual([r.status for r in failing.step_results], ["PASSED", "FAILED", "TODO"])
        self.assertIn("numbers differ", failing.step_results[1].actual_result)

    def test_logged_messages_become_the_actual_result(self):
        self.assertEqual(self.tests[0].step_results[-2].actual_result, "done")

    def test_identity_label_is_stable_and_jira_safe(self):
        label = self.tests[0].identity_label
        self.assertTrue(label.startswith("rf-sample-tests-passing-test-"))
        self.assertNotIn(" ", label)
        self.assertEqual(label, read_output(self.output)[0].identity_label)

    def test_key_tag_links_to_an_existing_test(self):
        self.assertEqual(self.tests[2].key_from_tags("SCRUM"), "SCRUM-42")
        self.assertIsNone(self.tests[0].key_from_tags("SCRUM"))

    def test_times_carry_a_utc_offset(self):
        self.assertIsNotNone(self.tests[0].start.utcoffset())


class FakeXray:
    """Records calls; existing holds tests Xray already has."""

    def __init__(self, existing=(), test_sets=(), test_plans=()):
        self.existing = list(existing)
        self.test_sets = list(test_sets)
        self.test_plans = list(test_plans)
        self.calls = []
        self.next_id = 1000

    def _new(self):
        self.next_id += 1
        return {"issueId": str(self.next_id), "jira": {"key": f"SCRUM-{self.next_id}"}}

    def find_tests(self, jql):
        self.calls.append(("find_tests", jql))
        return [t for t in self.existing if t["jira"]["key"] in jql
                or any(label in jql for label in t["jira"].get("labels", []))]

    def find_test_sets(self, jql):
        return self.test_sets

    def find_test_plans(self, jql):
        return self.test_plans

    def create_test(self, project, summary, description, labels, steps):
        self.calls.append(("create_test", summary, labels, steps))
        return self._new(), []

    def set_test_type(self, issue_id, name):
        self.calls.append(("set_test_type", issue_id, name))

    def replace_steps(self, issue_id, steps):
        self.calls.append(("replace_steps", issue_id))

    def create_test_set(self, project, name, ids, description=""):
        self.calls.append(("create_test_set", name, ids))
        return self._new(), []

    def add_tests_to_test_set(self, issue_id, ids):
        self.calls.append(("add_tests_to_test_set", issue_id, ids))
        return {"addedTests": ids}

    def create_test_plan(self, project, name, ids, description=""):
        self.calls.append(("create_test_plan", name, ids))
        return self._new(), []

    def add_tests_to_test_plan(self, issue_id, ids):
        self.calls.append(("add_tests_to_test_plan", issue_id, ids))
        return {"addedTests": ids}

    def import_execution(self, payload):
        self.calls.append(("import_execution", payload))
        return {"key": "SCRUM-999"}

    def names(self):
        return [c[0] for c in self.calls]


class PublisherTests(RobotFixture):
    def tagged_test_in_xray(self, steps=None):
        return {"issueId": "42", "testType": {"name": "Manual"},
                "steps": steps if steps is not None else [s.definition() for s in self.tests[2].steps],
                "jira": {"key": "SCRUM-42", "summary": "Tagged Test", "labels": []}}

    def test_first_run_creates_tests_set_plan_and_execution(self):
        xray = FakeXray(existing=[self.tagged_test_in_xray()])
        result = Publisher(xray, "SCRUM", log=lambda _: None).publish(
            self.output, "Sample set", "Regression", "summary", "description", "jenkins")

        self.assertEqual(xray.names().count("create_test"), 2)  # the tagged test already exists
        self.assertIn("create_test_set", xray.names())
        self.assertIn("create_test_plan", xray.names())
        payload = xray.calls[-1][1]
        self.assertEqual(payload["info"]["testPlanKey"], result["testPlan"])
        self.assertEqual(payload["info"]["testEnvironments"], ["jenkins"])
        self.assertEqual(payload["tests"][2]["testKey"], "SCRUM-42")
        self.assertEqual([s["status"] for s in payload["tests"][1]["steps"]], ["PASSED", "FAILED", "TODO"])
        self.assertEqual(result["testExecution"], "SCRUM-999")

    def test_later_runs_reuse_tests_set_and_plan(self):
        existing = [self.tagged_test_in_xray()]
        for i, test in enumerate(self.tests[:2]):
            existing.append({"issueId": str(i), "testType": {"name": "Manual"},
                             "steps": [s.definition() for s in test.steps],
                             "jira": {"key": f"SCRUM-{i}", "summary": test.name, "labels": [test.identity_label]}})
        test_set = {"issueId": "7", "jira": {"key": "SCRUM-7", "summary": "Sample set"}}
        plan = {"issueId": "8", "jira": {"key": "SCRUM-8", "summary": "Regression"}}
        xray = FakeXray(existing=existing, test_sets=[test_set], test_plans=[plan])
        Publisher(xray, "SCRUM", log=lambda _: None).publish(self.output, "Sample set", "Regression", "s", "d")

        names = xray.names()
        for unwanted in ("create_test", "replace_steps", "set_test_type", "create_test_set", "create_test_plan"):
            self.assertNotIn(unwanted, names)
        self.assertIn("add_tests_to_test_set", names)
        self.assertEqual(xray.calls[-1][1]["info"]["testPlanKey"], "SCRUM-8")

    def test_changed_keywords_rewrite_the_steps(self):
        xray = FakeXray(existing=[self.tagged_test_in_xray(steps=[{"action": "old", "data": "", "result": ""}])])
        Publisher(xray, "SCRUM", log=lambda _: None).publish(self.output, "Sample set", "Regression", "s", "d")
        self.assertIn(("replace_steps", "42"), xray.calls)

    def test_generic_test_is_switched_to_manual(self):
        generic = self.tagged_test_in_xray()
        generic["testType"] = {"name": "Generic"}
        xray = FakeXray(existing=[generic])
        Publisher(xray, "SCRUM", log=lambda _: None).publish(self.output, "Sample set", "Regression", "s", "d")
        self.assertIn(("set_test_type", "42", "Manual"), xray.calls)

    def test_plan_with_a_similar_name_is_not_reused(self):
        similar = {"issueId": "8", "jira": {"key": "SCRUM-8", "summary": "Regression 2"}}
        xray = FakeXray(existing=[self.tagged_test_in_xray()], test_plans=[similar])
        Publisher(xray, "SCRUM", log=lambda _: None).publish(self.output, "Sample set", "Regression", "s", "d")
        self.assertIn("create_test_plan", xray.names())

    def test_tag_for_a_missing_test_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "SCRUM-42"):
            Publisher(FakeXray(), "SCRUM", log=lambda _: None).publish(self.output, "Set", "Plan", "s", "d")


class CommandLineTests(RobotFixture):
    def test_publish_refuses_to_upload_outside_jenkins(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BUILD_URL", None)
            with mock.patch.object(cli, "XrayClient") as client, mock.patch("sys.stderr"):
                code = cli.main(["publish", "--output", str(self.output), "--project", "SCRUM",
                                 "--test-set", "Set", "--plan", "Plan"])
        self.assertEqual(code, 1)
        client.assert_not_called()

    def test_dry_run_writes_the_preview_and_sends_nothing(self):
        preview = self.dir / "preview.json"
        with mock.patch.object(cli, "XrayClient") as client, mock.patch("builtins.print"):
            code = cli.main(["publish", "--output", str(self.output), "--project", "SCRUM",
                             "--test-set", "Set", "--plan", "Plan", "--dry-run", str(preview)])
        self.assertEqual(code, 0)
        client.assert_not_called()
        data = json.loads(preview.read_text(encoding="utf-8"))
        self.assertEqual(len(data["tests"]), 3)
        self.assertEqual(data["import"]["tests"][2]["testKey"], "SCRUM-42")


class PayloadTests(RobotFixture):
    def test_payload_without_plan_or_environment(self):
        payload = build_import_payload("SCRUM", self.tests, ["A-1", "A-2", "A-3"], "s", "d")
        self.assertNotIn("testPlanKey", payload["info"])
        self.assertNotIn("testEnvironments", payload["info"])
        self.assertLessEqual(payload["info"]["startDate"], payload["info"]["finishDate"])

    def test_dry_run_marks_unknown_keys(self):
        data = dry_run(self.output, "SCRUM", "Set", "Plan", "s", "d")
        self.assertTrue(data["tests"][0]["key"].startswith("<rf-"))


if __name__ == "__main__":
    unittest.main()
