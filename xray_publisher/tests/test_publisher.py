"""
Tests for the Robot -> Xray publisher. A small Robot suite is run to produce a real output.xml, and a fake
Xray client records the calls, so nothing is sent anywhere.

    .venv\\Scripts\\python.exe -m unittest discover -s xray_publisher\\tests -t .
"""

import base64
import dataclasses
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import requests
import robot

from xray_publisher import __main__ as cli
from xray_publisher.publisher import Publisher, build_import_payload, dry_run
from xray_publisher.robot_results import identity_label, read_output
from xray_publisher.robot_tags import add_key_tags, robot_tests
from xray_publisher.xray_client import XrayClient, XrayError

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
    [Tags]    other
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

    def test_definition_describes_the_test_not_the_run(self):
        definition = self.tests[0].definition()
        self.assertIn("Test:  Passing Test", definition)
        self.assertIn("FOR    ${item}    IN    @{items}\n    Log    item ${item}", definition)
        self.assertEqual(definition, read_output(self.output)[0].definition())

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
        self.created = []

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

    def create_test(self, project, summary, description, labels, test_type, definition):
        self.calls.append(("create_test", summary, labels, test_type, definition))
        new = self._new()
        self.created.append(new["issueId"])
        return new, []

    def set_test_type(self, issue_id, name):
        self.calls.append(("set_test_type", issue_id, name))

    def remove_all_steps(self, issue_id):
        self.calls.append(("remove_all_steps", issue_id))

    def set_definition(self, issue_id, definition):
        self.calls.append(("set_definition", issue_id))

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
        self.imported = payload
        return {"id": "999", "key": "SCRUM-999", "self": "https://example.atlassian.net/rest/api/2/issue/999"}

    def names(self):
        return [c[0] for c in self.calls]


class FakeJira:
    def __init__(self):
        self.base_url = "https://example.atlassian.net"
        self.attached = []

    def attach(self, key, paths):
        self.attached.append((key, [p.name for p in paths]))
        return [p.name for p in paths]


class PublisherTests(RobotFixture):
    def tagged_test_in_xray(self, test_type="Robot", definition=None, steps=()):
        return {"issueId": "42", "testType": {"name": test_type},
                "unstructured": definition if definition is not None else self.tests[2].definition(),
                "steps": list(steps),
                "jira": {"key": "SCRUM-42", "summary": "Tagged Test", "labels": []}}

    def publish(self, xray, jira=None, environment=None):
        return Publisher(xray, "SCRUM", log=lambda _: None, jira=jira).publish(
            self.output, "Sample set", "Regression", "summary", "description", environment)

    def test_first_run_creates_robot_tests_set_plan_and_execution(self):
        xray = FakeXray(existing=[self.tagged_test_in_xray()])
        result = self.publish(xray, environment="squad")

        created = [c for c in xray.calls if c[0] == "create_test"]
        self.assertEqual(len(created), 2)  # the tagged test already exists
        self.assertTrue(all(c[3] == "Robot" for c in created))
        self.assertIn("Test:  Passing Test", created[0][4])
        self.assertIn("create_test_set", xray.names())
        self.assertIn("create_test_plan", xray.names())
        payload = xray.imported
        self.assertEqual(payload["info"]["testPlanKey"], result["testPlan"])
        self.assertEqual(payload["info"]["testEnvironments"], ["squad"])
        self.assertEqual(payload["tests"][2]["testKey"], "SCRUM-42")
        self.assertNotIn("steps", payload["tests"][1])
        self.assertEqual(result["testExecution"], "SCRUM-999")

    def test_run_comment_lists_keywords_and_the_failure(self):
        comment = build_import_payload("SCRUM", self.tests, ["A-1", "A-2", "A-3"], "s", "d")["tests"][1]["comment"]
        self.assertTrue(comment.startswith("Robot Framework: FAIL"))
        self.assertIn("PASS    Log    before", comment)
        self.assertIn("FAIL    Should Be Equal    1    2    msg=numbers differ", comment)
        self.assertIn("-> numbers differ", comment)
        self.assertIn("NOT RUN Log    never reached", comment)

    def test_each_run_carries_a_log_of_just_its_test_in_the_one_import(self):
        xray = FakeXray(existing=[self.tagged_test_in_xray()])
        self.publish(xray)
        self.assertEqual(xray.names().count("import_execution"), 1)
        runs = xray.imported["tests"]
        self.assertTrue(all(len(run["evidence"]) == 1 for run in runs))
        evidence = runs[2]["evidence"][0]  # the tagged test
        self.assertEqual(evidence["filename"], "SCRUM-42-robot-log.html")
        self.assertEqual(evidence["contentType"], "text/html")
        html = base64.b64decode(evidence["data"]).decode("utf-8")
        self.assertIn("Tagged Test", html)
        self.assertNotIn("Failing Test", html)

    def test_a_run_of_several_suites_puts_each_test_in_its_own_test_set(self):
        xray = FakeXray(existing=[self.tagged_test_in_xray()])
        sets = {"Passing Test": "Set A", "Failing Test": "Set B", "Tagged Test": "Set A"}
        result = Publisher(xray, "SCRUM", log=lambda _: None).publish(
            self.output, lambda t: sets[t.name], "Regression", "s", "d")
        created = [(c[1], len(c[2])) for c in xray.calls if c[0] == "create_test_set"]
        self.assertEqual(created, [("Set A", 2), ("Set B", 1)])
        plan = next(c for c in xray.calls if c[0] == "create_test_plan")
        self.assertEqual(len(plan[2]), 3)  # the plan has all of them
        self.assertEqual(xray.names().count("import_execution"), 1)
        self.assertEqual(len(xray.imported["tests"]), 3)
        self.assertEqual(result["testSet"].count(","), 1)

    def test_reports_are_attached_to_the_test_execution(self):
        (self.dir / "report.html").write_text("report", encoding="utf-8")
        (self.dir / "log.html").write_text("log", encoding="utf-8")
        jira = FakeJira()
        self.publish(FakeXray(existing=[self.tagged_test_in_xray()]), jira=jira)
        self.assertEqual(jira.attached, [("SCRUM-999", ["report.html", "log.html", "output.xml"])])

    def test_later_runs_reuse_tests_set_and_plan(self):
        existing = [self.tagged_test_in_xray()]
        for i, test in enumerate(self.tests[:2]):
            existing.append({"issueId": str(i), "testType": {"name": "Robot"}, "steps": [],
                             "unstructured": test.definition(),
                             "jira": {"key": f"SCRUM-{i}", "summary": test.name, "labels": [test.identity_label]}})
        test_set = {"issueId": "7", "jira": {"key": "SCRUM-7", "summary": "Sample set"}}
        plan = {"issueId": "8", "jira": {"key": "SCRUM-8", "summary": "Regression"}}
        xray = FakeXray(existing=existing, test_sets=[test_set], test_plans=[plan])
        result = self.publish(xray)

        names = xray.names()
        for unwanted in ("create_test", "set_definition", "set_test_type", "create_test_set", "create_test_plan"):
            self.assertNotIn(unwanted, names)
        self.assertIn("add_tests_to_test_set", names)
        self.assertEqual(xray.imported["info"]["testPlanKey"], "SCRUM-8")
        self.assertEqual([u["key"] for u in result["untagged"]], ["SCRUM-0", "SCRUM-1"])

    def test_changed_test_updates_the_definition(self):
        xray = FakeXray(existing=[self.tagged_test_in_xray(definition="old")])
        self.publish(xray)
        self.assertIn(("set_definition", "42"), xray.calls)

    def test_manual_test_is_converted_to_robot(self):
        manual = self.tagged_test_in_xray(test_type="Manual", definition="", steps=[{"id": "s1"}])
        xray = FakeXray(existing=[manual])
        self.publish(xray)
        calls = [c for c in xray.calls if c[1:2] == ("42",)]
        self.assertEqual([c[0] for c in calls], ["remove_all_steps", "set_test_type", "set_definition"])
        self.assertIn(("set_test_type", "42", "Robot"), xray.calls)

    def test_plan_with_a_similar_name_is_not_reused(self):
        similar = {"issueId": "8", "jira": {"key": "SCRUM-8", "summary": "Regression 2"}}
        xray = FakeXray(existing=[self.tagged_test_in_xray()], test_plans=[similar])
        self.publish(xray)
        self.assertIn("create_test_plan", xray.names())

    def test_create_makes_only_the_missing_tests_and_fills_the_test_set(self):
        known = {"issueId": "5", "testType": {"name": "Robot"}, "unstructured": "", "steps": [],
                 "jira": {"key": "SCRUM-5", "summary": "Passing Test", "labels": [self.tests[0].identity_label]}}
        xray = FakeXray(existing=[known])
        publisher = Publisher(xray, "SCRUM", log=lambda _: None)
        plan = publisher.plan_creation(self.tests)
        self.assertEqual([(t.name, bool(e)) for t, e in plan], [("Passing Test", True), ("Failing Test", False)])
        self.assertNotIn("create_test", xray.names())  # planning changes nothing

        keys = publisher.create_tests(plan, "Sample set")
        created = [c for c in xray.calls if c[0] == "create_test"]
        self.assertEqual([c[1] for c in created], ["Failing Test"])
        self.assertEqual(created[0][3], "Robot")
        self.assertEqual(keys["Passing Test"], "SCRUM-5")
        test_set = next(c for c in xray.calls if c[0] == "create_test_set")
        self.assertEqual(test_set[2], ["5", xray.created[0]])  # the existing test and the new one
        self.assertNotIn("import_execution", xray.names())  # never results

    def run_with_skip(self, name, skip):
        """The sample suite run again with --skip, into its own output.xml."""
        output = self.dir / f"{name}.xml"
        with open(os.devnull, "w") as null:
            robot.run(str(self.dir / "sample_tests.robot"), output=str(output), log="NONE", report="NONE",
                      skip=skip, stdout=null, stderr=null)
        return output

    def test_tests_skipped_by_an_unhealthy_service_are_not_published(self):
        output = self.run_with_skip("skip-smoke", ["smoke"])  # only "Passing Test" is tagged smoke
        xray = FakeXray(existing=[self.tagged_test_in_xray()])
        result = Publisher(xray, "SCRUM", log=lambda _: None).publish(output, "Sample set", "Regression", "s", "d")
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(xray.imported["tests"]), 2)
        self.assertNotIn("Passing Test", [c[1] for c in xray.calls if c[0] == "create_test"])

    def test_a_fully_skipped_suite_publishes_nothing(self):
        output = self.run_with_skip("skip-all", ["smoke", "SCRUM-42", "other"])
        self.assertTrue(all(t.skipped_by_option for t in read_output(output)))
        xray = FakeXray()
        result = Publisher(xray, "SCRUM", log=lambda _: None).publish(output, "Sample set", "Regression", "s", "d")
        self.assertIsNone(result["testExecution"])
        self.assertEqual(xray.calls, [])

    def test_only_the_skip_option_counts_as_a_health_skip(self):
        self.assertFalse(read_output(self.output)[0].skipped_by_option)  # a test that ran
        output = self.run_with_skip("skip-pattern", ["smo*"])  # a pattern: "... tag pattern."
        self.assertTrue(read_output(output)[0].skipped_by_option)
        skipped_in_test = dataclasses.replace(self.tests[0], status="TODO", message="Skipped by the test itself")
        self.assertFalse(skipped_in_test.skipped_by_option)

    def test_tag_for_a_missing_test_is_an_error(self):
        with self.assertRaisesRegex(ValueError, "SCRUM-42"):
            self.publish(FakeXray())


class TagFileTests(unittest.TestCase):
    ROBOT = (
        "*** Test Cases ***\r\n"
        "First\r\n"
        "    [Documentation]    Has tags\r\n"
        "    [Tags]    smoke    api\r\n"
        "    No Operation\r\n"
        "\r\n"
        "Second\r\n"
        "    [Documentation]    No tags\r\n"
        "    No Operation\r\n"
        "\r\n"
        "Third\r\n"
        "    [Tags]    SCRUM-7\r\n"
        "    No Operation\r\n"
    )

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "my_tests.robot"
        self.file.write_bytes(self.ROBOT.encode("utf-8"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_lists_tests_with_their_identity_and_key(self):
        tests = robot_tests(self.file, "SCRUM")
        self.assertEqual([(n, k) for n, _, k in tests], [("First", None), ("Second", None), ("Third", "SCRUM-7")])
        self.assertEqual(tests[0][1], identity_label("my_tests", "First"))

    def test_key_tags_are_added_and_the_file_keeps_its_style(self):
        changes = add_key_tags(self.file, {"First": "SCRUM-1", "Second": "SCRUM-2"})
        self.assertEqual([(c.test, c.key) for c in changes], [("First", "SCRUM-1"), ("Second", "SCRUM-2")])
        text = self.file.read_bytes().decode("utf-8")
        self.assertIn("    [Tags]    SCRUM-1    smoke    api\r\n", text)
        self.assertIn("    [Documentation]    No tags\r\n    [Tags]    SCRUM-2\r\n    No Operation", text)
        self.assertNotIn("\r\r", text)
        self.assertEqual(add_key_tags(self.file, {"First": "SCRUM-1"}), [])  # already there
        self.assertEqual([k for _, _, k in robot_tests(self.file, "SCRUM")], ["SCRUM-1", "SCRUM-2", "SCRUM-7"])


class CommandLineTests(RobotFixture):
    def test_publish_refuses_to_upload_outside_jenkins(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("BUILD_URL", None)
            with mock.patch.object(cli, "XrayClient") as client, mock.patch("sys.stderr"):
                code = cli.main(["publish", "--output", str(self.output), "--project", "SCRUM",
                                 "--test-set", "Set", "--plan", "Plan"])
        self.assertEqual(code, 1)
        client.assert_not_called()

    def test_publish_needs_the_jira_site_before_sending_anything(self):
        env = {"BUILD_URL": "http://jenkins/job/x/1/", "JIRA_USER": "u", "JIRA_API_TOKEN": "t"}
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("JIRA_BASE_URL", None)
            with mock.patch.object(cli, "XrayClient") as client, mock.patch("sys.stderr") as err:
                code = cli.main(["publish", "--output", str(self.output), "--project", "SCRUM",
                                 "--test-set", "Set", "--plan", "Plan"])
        self.assertEqual(code, 1)
        client.assert_not_called()
        self.assertIn("JIRA_BASE_URL", "".join(str(c) for c in err.write.call_args_list))

    def test_create_asks_first_and_changes_nothing_without_yes(self):
        xray = FakeXray()
        with mock.patch.object(cli, "XrayClient", return_value=xray), mock.patch.object(cli, "load_credentials",
                return_value=("id", "secret", "test")), mock.patch("builtins.input", return_value="no"), \
                mock.patch("builtins.print"), mock.patch.object(cli, "add_key_tags") as tagger:
            code = cli.main(["create", "--suite", "grpc", "--output", str(self.output), "--project", "SCRUM"])
        self.assertEqual(code, 0)  # saying no is not an error
        self.assertNotIn("create_test", xray.names())
        tagger.assert_not_called()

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


class SuiteTestSetTests(unittest.TestCase):
    def test_merged_results_map_each_test_to_its_suites_test_set(self):
        test = mock.Mock(source="C:/lab/kafka-pipeline/tests/kafka_es_pipeline_tests.robot")
        self.assertEqual(cli.suite_test_set(test), "Kafka pipeline")

    def test_a_test_from_another_file_is_an_error(self):
        test = mock.Mock(source="C:/elsewhere/other.robot")
        test.name = "Other"
        with self.assertRaisesRegex(ValueError, "not one of the lab's suites"):
            cli.suite_test_set(test)


class PayloadTests(RobotFixture):
    def test_payload_without_plan_or_environment(self):
        payload = build_import_payload("SCRUM", self.tests, ["A-1", "A-2", "A-3"], "s", "d")
        self.assertNotIn("testPlanKey", payload["info"])
        self.assertNotIn("testEnvironments", payload["info"])
        self.assertLessEqual(payload["info"]["startDate"], payload["info"]["finishDate"])

    def test_dry_run_marks_unknown_keys(self):
        data = dry_run(self.output, "SCRUM", "Set", "Plan", "s", "d")
        self.assertTrue(data["tests"][0]["key"].startswith("<rf-"))
        self.assertEqual(data["tests"][0]["testSet"], "Set")

    def test_dry_run_of_several_suites_shows_each_tests_set(self):
        data = dry_run(self.output, "SCRUM", lambda t: f"Set of {t.name}", "Plan", "s", "d")
        self.assertEqual(data["tests"][1]["testSet"], "Set of Failing Test")


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code = status
        self.body = body if body is not None else {}
        self.text = json.dumps(self.body)

    def json(self):
        return self.body


class FakeSession:
    """Answers POSTs from a list: a FakeResponse, or an exception to raise."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.headers = {}
        self.posts = []

    def post(self, url, json=None, timeout=None):
        self.posts.append(url)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


class RetryTests(unittest.TestCase):
    def client(self, answers):
        """An XrayClient past authentication, on a fake session."""
        client = XrayClient.__new__(XrayClient)
        client.base_url, client.timeout, client.session = "https://xray.test", 5, FakeSession(answers)
        return client

    def setUp(self):
        patcher = mock.patch("xray_publisher.xray_client.time.sleep")
        self.sleep = patcher.start()
        self.addCleanup(patcher.stop)
        self.stderr = mock.patch("sys.stderr").start()
        self.addCleanup(mock.patch.stopall)

    def test_safe_calls_are_retried_after_temporary_failures(self):
        ok = FakeResponse(200, {"data": {"getTests": {"total": 0, "results": []}}})
        client = self.client([FakeResponse(502), requests.ConnectionError("reset"), ok])
        self.assertEqual(client.find_tests("project = SCRUM"), [])
        self.assertEqual(len(client.session.posts), 3)
        self.assertEqual([c.args[0] for c in self.sleep.call_args_list], [5, 15])

    def test_safe_calls_give_up_after_three_attempts(self):
        client = self.client([FakeResponse(503)] * 3)
        with self.assertRaisesRegex(XrayError, r"unavailable \(HTTP 503\).*not the credentials"):
            client.set_definition("42", "text")
        self.assertEqual(len(client.session.posts), 3)

    def test_calls_that_create_something_are_never_repeated(self):
        for call in (lambda c: c.import_execution({"tests": []}),
                     lambda c: c.create_test("SCRUM", "t", "d", [], "Robot", "def"),
                     lambda c: c.create_test_set("SCRUM", "Set", ["1"])):
            client = self.client([FakeResponse(502), FakeResponse(200, {"data": {}})])
            with self.assertRaisesRegex(XrayError, "not repeated automatically"):
                call(client)
            self.assertEqual(len(client.session.posts), 1)
        self.sleep.assert_not_called()

    def test_errors_that_are_not_temporary_fail_at_once(self):
        client = self.client([FakeResponse(400, {"error": "bad"})])
        with self.assertRaisesRegex(XrayError, "HTTP 400"):
            client.find_tests("project = SCRUM")
        self.assertEqual(len(client.session.posts), 1)

    def test_authentication_messages(self):
        with mock.patch("xray_publisher.xray_client.requests.Session",
                        return_value=FakeSession([FakeResponse(401)])):
            with self.assertRaisesRegex(XrayError, "check the client ID and secret"):
                XrayClient("id", "secret", base_url="https://xray.test")
        with mock.patch("xray_publisher.xray_client.requests.Session",
                        return_value=FakeSession([FakeResponse(502)] * 3)):
            with self.assertRaisesRegex(XrayError, "unavailable.*not the credentials"):
                XrayClient("id", "secret", base_url="https://xray.test")



class MlInsightsTest(unittest.TestCase):
    """The "ML insights" comment on a build's Test Execution (stage 3): Jenkins only, or a dry run."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        (self.dir / "all").mkdir()
        self.insights = self.dir / "all" / "ml-insights.json"
        self.insights.write_text(json.dumps(INSIGHT), encoding="utf-8")
        self.result = self.dir / "xray-result.json"
        self.result.write_text(json.dumps({"testExecution": "SCRUM-999"}), encoding="utf-8")

    def run_cli(self, *extra, env=None):
        args = ["ml-insights", "--insights", str(self.insights), "--result-file", str(self.result), *extra]
        with mock.patch.dict(os.environ, env or {}, clear=False):
            if not env:
                os.environ.pop("BUILD_URL", None)
            return cli.main(args)

    def test_local_runs_refuse_and_dry_runs_send_nothing(self):
        with mock.patch.object(cli, "jira_from_environment") as jira, mock.patch("sys.stderr"):
            self.assertEqual(self.run_cli(), 1)
            preview = self.dir / "preview.json"
            self.assertEqual(self.run_cli("--dry-run", str(preview)), 0)
        jira.assert_not_called()
        sent = json.loads(preview.read_text(encoding="utf-8"))
        self.assertEqual(sent["issue"], "SCRUM-999")
        self.assertEqual(sent["body"]["content"][0]["content"][0]["text"], "ML insights")

    def test_jenkins_adds_the_comment(self):
        jira = mock.Mock(base_url="https://site.test")
        with mock.patch.object(cli, "jira_from_environment", return_value=jira):
            self.assertEqual(self.run_cli(env={"BUILD_URL": "http://127.0.0.1:8090/job/lab-all/9/"}), 0)
        key, body = jira.comment.call_args.args
        self.assertEqual(key, "SCRUM-999")
        self.assertIn("lab-all/9/artifact/results/all/ml-insights.html", json.dumps(body))

    def test_no_test_execution_no_comment(self):
        self.result.write_text(json.dumps({"testExecution": None}), encoding="utf-8")
        with mock.patch.object(cli, "jira_from_environment") as jira:
            self.assertEqual(self.run_cli(env={"BUILD_URL": "http://jenkins/job/x/1/"}), 0)
        jira.assert_not_called()

    def test_jira_comment_request(self):
        from xray_publisher.jira_client import JiraClient, JiraError
        response = mock.Mock(status_code=201)
        response.json.return_value = {"id": "10001"}
        with mock.patch("xray_publisher.jira_client.requests.post", return_value=response) as post:
            self.assertEqual(JiraClient("https://site.test", "u", "t").comment("SCRUM-1", {"type": "doc"}), "10001")
        self.assertEqual(post.call_args.args[0], "https://site.test/rest/api/3/issue/SCRUM-1/comment")
        self.assertEqual(post.call_args.kwargs["json"], {"body": {"type": "doc"}})
        response.status_code = 401
        with mock.patch("xray_publisher.jira_client.requests.post", return_value=response):
            with self.assertRaises(JiraError):
                JiraClient("https://site.test", "u", "t").comment("SCRUM-1", {})


INSIGHT = {
    "schema": 1, "advisory": True, "job": "lab-all", "build": "9", "commit": "abcdef1234567", "judged_as": None,
    "generated": "2026-12-26T10:00:00Z", "switched_on": {"fault_injection": None, "mutant": None}, "label": None,
    "health": {"status": "normal", "comparable_builds": 6, "text": "normal (compared with 6 builds)", "flags": [],
               "tests": [], "reasons": []},
    "forest": {}, "root_cause": None, "changes": {"changes": []}, "run_time": None, "triage": None,
    "flaky": {"builds": 6, "tests": []},
    "gaps": {s: {"text": []} for s in ("grpc", "dead_letters", "kafka", "traceability")},
    "lineage": {"dataset": {"snapshot": "0" * 64, "builds": 6}, "models": [{"name": "build-health", "version": "1"}],
                "code_commit": "abcdef1"},
}


if __name__ == "__main__":
    unittest.main()
