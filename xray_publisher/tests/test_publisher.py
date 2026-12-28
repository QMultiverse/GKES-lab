"""
Tests for the Robot -> Xray publisher. A small Robot suite is run to produce a real output.xml, and a fake
Xray client records the calls, so nothing is sent anywhere.

    .venv\\Scripts\\python.exe -m pytest xray_publisher\\tests\\test_publisher.py
"""

import base64
import dataclasses
import json
import os
from types import SimpleNamespace

import pytest
import requests
import robot

from xray_publisher import __main__ as cli
from xray_publisher.jira_client import JiraClient, JiraError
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


# The sample suite is run once for the whole file: running Robot is the slow part


@pytest.fixture(scope="module")
def robot_dir(tmp_path_factory):
    folder = tmp_path_factory.mktemp("robot")
    (folder / "sample_tests.robot").write_text(SUITE, encoding="utf-8")
    with open(os.devnull, "w") as null:
        robot.run(str(folder / "sample_tests.robot"), outputdir=str(folder), log="NONE", report="NONE",
                  stdout=null, stderr=null)
    return folder


@pytest.fixture(scope="module")
def output(robot_dir):
    return robot_dir / "output.xml"


@pytest.fixture(scope="module")
def tests(output):
    return read_output(output)


# --- reading output.xml ---


def test_steps_follow_the_top_level_keywords(tests):
    passing = tests[0]
    actions = [s.action for s in passing.steps]
    assert actions == [
        "[Setup]    Log    preparing",
        "${items}=    Create List    a    b",
        "FOR    ${item}    IN    @{items}",
        "IF    $items",
        "Log    done",
        "[Teardown]    Log    cleaning up",
    ]
    assert passing.steps[2].data == "  Log    item ${item}"
    assert passing.steps[3].data == "  Log    has items\nELSE\n  Fail    no items"
    assert all(r.status == "PASSED" for r in passing.step_results)
    assert passing.status == "PASSED"


def test_failure_is_recorded_on_the_failing_step(tests):
    failing = tests[1]
    assert failing.status == "FAILED"
    assert [r.status for r in failing.step_results] == ["PASSED", "FAILED", "TODO"]
    assert "numbers differ" in failing.step_results[1].actual_result


def test_logged_messages_become_the_actual_result(tests):
    assert tests[0].step_results[-2].actual_result == "done"


def test_identity_label_is_stable_and_jira_safe(tests, output):
    label = tests[0].identity_label
    assert label.startswith("rf-sample-tests-passing-test-")
    assert " " not in label
    assert label == read_output(output)[0].identity_label


def test_key_tag_links_to_an_existing_test(tests):
    assert tests[2].key_from_tags("SCRUM") == "SCRUM-42"
    assert tests[0].key_from_tags("SCRUM") is None


def test_definition_describes_the_test_not_the_run(tests, output):
    definition = tests[0].definition()
    assert "Test:  Passing Test" in definition
    assert "FOR    ${item}    IN    @{items}\n    Log    item ${item}" in definition
    assert definition == read_output(output)[0].definition()


def test_times_carry_a_utc_offset(tests):
    assert tests[0].start.utcoffset() is not None


# --- publishing, against a fake Xray ---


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


def tagged_test_in_xray(tests, test_type="Robot", definition=None, steps=()):
    return {"issueId": "42", "testType": {"name": test_type},
            "unstructured": definition if definition is not None else tests[2].definition(),
            "steps": list(steps),
            "jira": {"key": "SCRUM-42", "summary": "Tagged Test", "labels": []}}


def publish(output, xray, jira=None, environment=None):
    return Publisher(xray, "SCRUM", log=lambda _: None, jira=jira).publish(
        output, "Sample set", "Regression", "summary", "description", environment)


def test_first_run_creates_robot_tests_set_plan_and_execution(tests, output):
    xray = FakeXray(existing=[tagged_test_in_xray(tests)])
    result = publish(output, xray, environment="squad")

    created = [c for c in xray.calls if c[0] == "create_test"]
    assert len(created) == 2  # the tagged test already exists
    assert all(c[3] == "Robot" for c in created)
    assert "Test:  Passing Test" in created[0][4]
    assert "create_test_set" in xray.names()
    assert "create_test_plan" in xray.names()
    payload = xray.imported
    assert payload["info"]["testPlanKey"] == result["testPlan"]
    assert payload["info"]["testEnvironments"] == ["squad"]
    assert payload["tests"][2]["testKey"] == "SCRUM-42"
    assert "steps" not in payload["tests"][1]
    assert result["testExecution"] == "SCRUM-999"


def test_run_comment_lists_keywords_and_the_failure(tests):
    comment = build_import_payload("SCRUM", tests, ["A-1", "A-2", "A-3"], "s", "d")["tests"][1]["comment"]
    assert comment.startswith("Robot Framework: FAIL")
    assert "PASS    Log    before" in comment
    assert "FAIL    Should Be Equal    1    2    msg=numbers differ" in comment
    assert "-> numbers differ" in comment
    assert "NOT RUN Log    never reached" in comment


def test_each_run_carries_a_log_of_just_its_test_in_the_one_import(tests, output):
    xray = FakeXray(existing=[tagged_test_in_xray(tests)])
    publish(output, xray)
    assert xray.names().count("import_execution") == 1
    runs = xray.imported["tests"]
    assert all(len(run["evidence"]) == 1 for run in runs)
    evidence = runs[2]["evidence"][0]  # the tagged test
    assert evidence["filename"] == "SCRUM-42-robot-log.html"
    assert evidence["contentType"] == "text/html"
    html = base64.b64decode(evidence["data"]).decode("utf-8")
    assert "Tagged Test" in html
    assert "Failing Test" not in html


def test_a_run_of_several_suites_puts_each_test_in_its_own_test_set(tests, output):
    xray = FakeXray(existing=[tagged_test_in_xray(tests)])
    sets = {"Passing Test": "Set A", "Failing Test": "Set B", "Tagged Test": "Set A"}
    result = Publisher(xray, "SCRUM", log=lambda _: None).publish(
        output, lambda t: sets[t.name], "Regression", "s", "d")
    created = [(c[1], len(c[2])) for c in xray.calls if c[0] == "create_test_set"]
    assert created == [("Set A", 2), ("Set B", 1)]
    plan = next(c for c in xray.calls if c[0] == "create_test_plan")
    assert len(plan[2]) == 3  # the plan has all of them
    assert xray.names().count("import_execution") == 1
    assert len(xray.imported["tests"]) == 3
    assert result["testSet"].count(",") == 1


def test_reports_are_attached_to_the_test_execution(tests, output, robot_dir):
    (robot_dir / "report.html").write_text("report", encoding="utf-8")
    (robot_dir / "log.html").write_text("log", encoding="utf-8")
    jira = FakeJira()
    publish(output, FakeXray(existing=[tagged_test_in_xray(tests)]), jira=jira)
    assert jira.attached == [("SCRUM-999", ["report.html", "log.html", "output.xml"])]


def test_later_runs_reuse_tests_set_and_plan(tests, output):
    existing = [tagged_test_in_xray(tests)]
    for i, test in enumerate(tests[:2]):
        existing.append({"issueId": str(i), "testType": {"name": "Robot"}, "steps": [],
                         "unstructured": test.definition(),
                         "jira": {"key": f"SCRUM-{i}", "summary": test.name, "labels": [test.identity_label]}})
    test_set = {"issueId": "7", "jira": {"key": "SCRUM-7", "summary": "Sample set"}}
    plan = {"issueId": "8", "jira": {"key": "SCRUM-8", "summary": "Regression"}}
    xray = FakeXray(existing=existing, test_sets=[test_set], test_plans=[plan])
    result = publish(output, xray)

    names = xray.names()
    for unwanted in ("create_test", "set_definition", "set_test_type", "create_test_set", "create_test_plan"):
        assert unwanted not in names
    assert "add_tests_to_test_set" in names
    assert xray.imported["info"]["testPlanKey"] == "SCRUM-8"
    assert [u["key"] for u in result["untagged"]] == ["SCRUM-0", "SCRUM-1"]


def test_changed_test_updates_the_definition(tests, output):
    xray = FakeXray(existing=[tagged_test_in_xray(tests, definition="old")])
    publish(output, xray)
    assert ("set_definition", "42") in xray.calls


def test_manual_test_is_converted_to_robot(tests, output):
    manual = tagged_test_in_xray(tests, test_type="Manual", definition="", steps=[{"id": "s1"}])
    xray = FakeXray(existing=[manual])
    publish(output, xray)
    calls = [c for c in xray.calls if c[1:2] == ("42",)]
    assert [c[0] for c in calls] == ["remove_all_steps", "set_test_type", "set_definition"]
    assert ("set_test_type", "42", "Robot") in xray.calls


def test_plan_with_a_similar_name_is_not_reused(tests, output):
    similar = {"issueId": "8", "jira": {"key": "SCRUM-8", "summary": "Regression 2"}}
    xray = FakeXray(existing=[tagged_test_in_xray(tests)], test_plans=[similar])
    publish(output, xray)
    assert "create_test_plan" in xray.names()


def test_create_makes_only_the_missing_tests_and_fills_the_test_set(tests):
    known = {"issueId": "5", "testType": {"name": "Robot"}, "unstructured": "", "steps": [],
             "jira": {"key": "SCRUM-5", "summary": "Passing Test", "labels": [tests[0].identity_label]}}
    xray = FakeXray(existing=[known])
    publisher = Publisher(xray, "SCRUM", log=lambda _: None)
    plan = publisher.plan_creation(tests)
    assert [(t.name, bool(e)) for t, e in plan] == [("Passing Test", True), ("Failing Test", False)]
    assert "create_test" not in xray.names()  # planning changes nothing

    keys = publisher.create_tests(plan, "Sample set")
    created = [c for c in xray.calls if c[0] == "create_test"]
    assert [c[1] for c in created] == ["Failing Test"]
    assert created[0][3] == "Robot"
    assert keys["Passing Test"] == "SCRUM-5"
    test_set = next(c for c in xray.calls if c[0] == "create_test_set")
    assert test_set[2] == ["5", xray.created[0]]  # the existing test and the new one
    assert "import_execution" not in xray.names()  # never results


def run_with_skip(robot_dir, name, skip):
    """The sample suite run again with --skip, into its own output.xml."""
    output = robot_dir / f"{name}.xml"
    with open(os.devnull, "w") as null:
        robot.run(str(robot_dir / "sample_tests.robot"), output=str(output), log="NONE", report="NONE",
                  skip=skip, stdout=null, stderr=null)
    return output


def test_tests_skipped_by_an_unhealthy_service_are_not_published(tests, robot_dir):
    output = run_with_skip(robot_dir, "skip-smoke", ["smoke"])  # only "Passing Test" is tagged smoke
    xray = FakeXray(existing=[tagged_test_in_xray(tests)])
    result = Publisher(xray, "SCRUM", log=lambda _: None).publish(output, "Sample set", "Regression", "s", "d")
    assert result["skipped"] == 1
    assert len(xray.imported["tests"]) == 2
    assert "Passing Test" not in [c[1] for c in xray.calls if c[0] == "create_test"]


def test_a_fully_skipped_suite_publishes_nothing(robot_dir):
    output = run_with_skip(robot_dir, "skip-all", ["smoke", "SCRUM-42", "other"])
    assert all(t.skipped_by_option for t in read_output(output))
    xray = FakeXray()
    result = Publisher(xray, "SCRUM", log=lambda _: None).publish(output, "Sample set", "Regression", "s", "d")
    assert result["testExecution"] is None
    assert xray.calls == []


def test_only_the_skip_option_counts_as_a_health_skip(tests, output, robot_dir):
    assert not read_output(output)[0].skipped_by_option  # a test that ran
    skipped = run_with_skip(robot_dir, "skip-pattern", ["smo*"])  # a pattern: "... tag pattern."
    assert read_output(skipped)[0].skipped_by_option
    skipped_in_test = dataclasses.replace(tests[0], status="TODO", message="Skipped by the test itself")
    assert not skipped_in_test.skipped_by_option


def test_tag_for_a_missing_test_is_an_error(output):
    with pytest.raises(ValueError, match="SCRUM-42"):
        publish(output, FakeXray())


# --- key tags in a .robot file ---


TAG_FILE = (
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


@pytest.fixture
def robot_file(tmp_path):
    path = tmp_path / "my_tests.robot"
    path.write_bytes(TAG_FILE.encode("utf-8"))
    return path


def test_lists_tests_with_their_identity_and_key(robot_file):
    found = robot_tests(robot_file, "SCRUM")
    assert [(n, k) for n, _, k in found] == [("First", None), ("Second", None), ("Third", "SCRUM-7")]
    assert found[0][1] == identity_label("my_tests", "First")


def test_key_tags_are_added_and_the_file_keeps_its_style(robot_file):
    changes = add_key_tags(robot_file, {"First": "SCRUM-1", "Second": "SCRUM-2"})
    assert [(c.test, c.key) for c in changes] == [("First", "SCRUM-1"), ("Second", "SCRUM-2")]
    text = robot_file.read_bytes().decode("utf-8")
    assert "    [Tags]    SCRUM-1    smoke    api\r\n" in text
    assert "    [Documentation]    No tags\r\n    [Tags]    SCRUM-2\r\n    No Operation" in text
    assert "\r\r" not in text
    assert add_key_tags(robot_file, {"First": "SCRUM-1"}) == []  # already there
    assert [k for _, _, k in robot_tests(robot_file, "SCRUM")] == ["SCRUM-1", "SCRUM-2", "SCRUM-7"]


# --- the command line ---


def test_publish_refuses_to_upload_outside_jenkins(output, monkeypatch, mocker):
    monkeypatch.delenv("BUILD_URL", raising=False)
    client = mocker.patch.object(cli, "XrayClient")
    code = cli.main(["publish", "--output", str(output), "--project", "SCRUM", "--test-set", "Set", "--plan", "Plan"])
    assert code == 1
    client.assert_not_called()


def test_publish_needs_the_jira_site_before_sending_anything(output, monkeypatch, mocker, capsys):
    monkeypatch.setenv("BUILD_URL", "http://jenkins/job/x/1/")
    monkeypatch.setenv("JIRA_USER", "u")
    monkeypatch.setenv("JIRA_API_TOKEN", "t")
    monkeypatch.delenv("JIRA_BASE_URL", raising=False)
    client = mocker.patch.object(cli, "XrayClient")
    code = cli.main(["publish", "--output", str(output), "--project", "SCRUM", "--test-set", "Set", "--plan", "Plan"])
    assert code == 1
    client.assert_not_called()
    assert "JIRA_BASE_URL" in capsys.readouterr().err


def test_create_asks_first_and_changes_nothing_without_yes(output, monkeypatch, mocker):
    xray = FakeXray()
    monkeypatch.setattr(cli, "XrayClient", lambda *args, **kwargs: xray)
    monkeypatch.setattr(cli, "load_credentials", lambda *args, **kwargs: ("id", "secret", "test"))
    monkeypatch.setattr("builtins.input", lambda *args: "no")
    tagger = mocker.patch.object(cli, "add_key_tags")
    code = cli.main(["create", "--suite", "grpc", "--output", str(output), "--project", "SCRUM"])
    assert code == 0  # saying no is not an error
    assert "create_test" not in xray.names()
    tagger.assert_not_called()


def test_dry_run_writes_the_preview_and_sends_nothing(output, tmp_path, mocker):
    preview = tmp_path / "preview.json"
    client = mocker.patch.object(cli, "XrayClient")
    code = cli.main(["publish", "--output", str(output), "--project", "SCRUM",
                     "--test-set", "Set", "--plan", "Plan", "--dry-run", str(preview)])
    assert code == 0
    client.assert_not_called()
    data = json.loads(preview.read_text(encoding="utf-8"))
    assert len(data["tests"]) == 3
    assert data["import"]["tests"][2]["testKey"] == "SCRUM-42"


# --- the Test Set of each suite in merged results ---


def test_merged_results_map_each_test_to_its_suites_test_set():
    test = SimpleNamespace(source="C:/lab/kafka-pipeline/tests/kafka_es_pipeline_tests.robot", name="Kafka test")
    assert cli.suite_test_set(test) == "Kafka pipeline"


def test_a_test_from_another_file_is_an_error():
    test = SimpleNamespace(source="C:/elsewhere/other.robot", name="Other")
    with pytest.raises(ValueError, match="not one of the lab's suites"):
        cli.suite_test_set(test)


# --- the import payload and the dry run ---


def test_payload_without_plan_or_environment(tests):
    payload = build_import_payload("SCRUM", tests, ["A-1", "A-2", "A-3"], "s", "d")
    assert "testPlanKey" not in payload["info"]
    assert "testEnvironments" not in payload["info"]
    assert payload["info"]["startDate"] <= payload["info"]["finishDate"]


def test_dry_run_marks_unknown_keys(output):
    data = dry_run(output, "SCRUM", "Set", "Plan", "s", "d")
    assert data["tests"][0]["key"].startswith("<rf-")
    assert data["tests"][0]["testSet"] == "Set"


def test_dry_run_of_several_suites_shows_each_tests_set(output):
    data = dry_run(output, "SCRUM", lambda t: f"Set of {t.name}", "Plan", "s", "d")
    assert data["tests"][1]["testSet"] == "Set of Failing Test"


# --- retries, on a fake HTTP session ---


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


def xray_client(answers):
    """An XrayClient past authentication, on a fake session."""
    client = XrayClient.__new__(XrayClient)
    client.base_url, client.timeout, client.session = "https://xray.test", 5, FakeSession(answers)
    return client


@pytest.fixture
def sleep(mocker):
    """No real waiting between retries; the mock records how long each wait would have been."""
    return mocker.patch("xray_publisher.xray_client.time.sleep")


def test_safe_calls_are_retried_after_temporary_failures(sleep):
    ok = FakeResponse(200, {"data": {"getTests": {"total": 0, "results": []}}})
    client = xray_client([FakeResponse(502), requests.ConnectionError("reset"), ok])
    assert client.find_tests("project = SCRUM") == []
    assert len(client.session.posts) == 3
    assert [c.args[0] for c in sleep.call_args_list] == [5, 15]


@pytest.mark.usefixtures("sleep")
def test_safe_calls_give_up_after_three_attempts():
    client = xray_client([FakeResponse(503)] * 3)
    with pytest.raises(XrayError, match=r"unavailable \(HTTP 503\).*not the credentials"):
        client.set_definition("42", "text")
    assert len(client.session.posts) == 3


def test_calls_that_create_something_are_never_repeated(sleep):
    for call in (lambda c: c.import_execution({"tests": []}),
                 lambda c: c.create_test("SCRUM", "t", "d", [], "Robot", "def"),
                 lambda c: c.create_test_set("SCRUM", "Set", ["1"])):
        client = xray_client([FakeResponse(502), FakeResponse(200, {"data": {}})])
        with pytest.raises(XrayError, match="not repeated automatically"):
            call(client)
        assert len(client.session.posts) == 1
    sleep.assert_not_called()


@pytest.mark.usefixtures("sleep")
def test_errors_that_are_not_temporary_fail_at_once():
    client = xray_client([FakeResponse(400, {"error": "bad"})])
    with pytest.raises(XrayError, match="HTTP 400"):
        client.find_tests("project = SCRUM")
    assert len(client.session.posts) == 1


@pytest.mark.usefixtures("sleep")
def test_authentication_messages(monkeypatch):
    monkeypatch.setattr("xray_publisher.xray_client.requests.Session", lambda: FakeSession([FakeResponse(401)]))
    with pytest.raises(XrayError, match="check the client ID and secret"):
        XrayClient("id", "secret", base_url="https://xray.test")
    monkeypatch.setattr("xray_publisher.xray_client.requests.Session", lambda: FakeSession([FakeResponse(502)] * 3))
    with pytest.raises(XrayError, match="unavailable.*not the credentials"):
        XrayClient("id", "secret", base_url="https://xray.test")


# --- the "ML insights" comment on a build's Test Execution (stage 3): Jenkins only, or a dry run ---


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


@pytest.fixture
def insights_file(tmp_path):
    (tmp_path / "all").mkdir()
    path = tmp_path / "all" / "ml-insights.json"
    path.write_text(json.dumps(INSIGHT), encoding="utf-8")
    return path


@pytest.fixture
def result_file(tmp_path):
    path = tmp_path / "xray-result.json"
    path.write_text(json.dumps({"testExecution": "SCRUM-999"}), encoding="utf-8")
    return path


def run_cli(insights_file, result_file, *extra):
    return cli.main(["ml-insights", "--insights", str(insights_file), "--result-file", str(result_file), *extra])


def test_local_runs_refuse_and_dry_runs_send_nothing(insights_file, result_file, tmp_path, monkeypatch, mocker):
    monkeypatch.delenv("BUILD_URL", raising=False)
    jira = mocker.patch.object(cli, "jira_from_environment")
    assert run_cli(insights_file, result_file) == 1
    preview = tmp_path / "preview.json"
    assert run_cli(insights_file, result_file, "--dry-run", str(preview)) == 0
    jira.assert_not_called()
    sent = json.loads(preview.read_text(encoding="utf-8"))
    assert sent["issue"] == "SCRUM-999"
    assert sent["body"]["content"][0]["content"][0]["text"] == "ML insights"


def test_jenkins_adds_the_comment(insights_file, result_file, monkeypatch, mocker):
    monkeypatch.setenv("BUILD_URL", "http://127.0.0.1:8090/job/lab-all/9/")
    jira = mocker.Mock(base_url="https://site.test")
    monkeypatch.setattr(cli, "jira_from_environment", lambda *args, **kwargs: jira)
    assert run_cli(insights_file, result_file) == 0
    key, body = jira.comment.call_args.args
    assert key == "SCRUM-999"
    assert "lab-all/9/artifact/results/all/ml-insights.html" in json.dumps(body)


def test_no_test_execution_no_comment(insights_file, result_file, monkeypatch, mocker):
    result_file.write_text(json.dumps({"testExecution": None}), encoding="utf-8")
    monkeypatch.setenv("BUILD_URL", "http://jenkins/job/x/1/")
    jira = mocker.patch.object(cli, "jira_from_environment")
    assert run_cli(insights_file, result_file) == 0
    jira.assert_not_called()


def test_jira_comment_request(mocker):
    response = mocker.Mock(status_code=201)
    response.json.return_value = {"id": "10001"}
    post = mocker.patch("xray_publisher.jira_client.requests.post", return_value=response)
    assert JiraClient("https://site.test", "u", "t").comment("SCRUM-1", {"type": "doc"}) == "10001"
    assert post.call_args.args[0] == "https://site.test/rest/api/3/issue/SCRUM-1/comment"
    assert post.call_args.kwargs["json"] == {"body": {"type": "doc"}}
    response.status_code = 401  # the same fake post, now refused
    with pytest.raises(JiraError):
        JiraClient("https://site.test", "u", "t").comment("SCRUM-1", {})
