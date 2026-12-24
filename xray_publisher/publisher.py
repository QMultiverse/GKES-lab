"""
Publishes one Robot Framework run to Xray:

1. find each Robot test's Xray Test: by its Jira key tag (e.g. SCRUM-25), else by its identity label
   (rf-<suite file>-<test name>-<hash>); create it if there is none
2. keep each Test an automated test of type Robot (unstructured), with the Robot test as its definition
   (updated only when the test changed); tests of another type, such as Manual, are converted
3. make sure the Tests are in the suite's Test Set (found by exact name, created if missing)
4. make sure the Test Plan exists (found by exact name, created if missing) and contains the Tests
5. import the results as a new Test Execution inside that Test Plan: each run's comment lists the
   keywords with their status
6. attach a log.html of just that test to each run (evidence), and the run's full report.html, log.html
   and output.xml to the Test Execution
"""

import base64
import re
import tempfile
import time
from datetime import datetime
from pathlib import Path

from .robot_logs import single_test_log
from .robot_results import read_output

CHUNK = 50  # issues per JQL "in (...)" clause
TEST_TYPE = "Robot"  # an unstructured test type in the Xray project
REPORT_FILES = ("report.html", "log.html", "output.xml")
# Xray creates a new Test Execution's test runs shortly after the import: seconds to wait before asking again
RUN_WAITS = (2, 4, 8, 16)


def run_comment(test):
    """The test run's comment: the outcome, then each keyword with its status (Jira wiki markup)."""
    outcome = f"Robot Framework: {'PASS' if test.status == 'PASSED' else 'FAIL' if test.status == 'FAILED' else 'SKIP'}"
    lines = [outcome]
    if test.message:
        lines.append(test.message)
    lines += ["{noformat}", test.keyword_report(), "{noformat}"]
    return "\n".join(lines)


def build_import_payload(project_key, tests, keys, summary, description, plan_key=None, environment=None):
    """Xray JSON results for the run. keys: one Test key per Robot test, in the same order."""
    starts = [t.start for t in tests if t.start]
    ends = [t.end for t in tests if t.end]
    info = {"project": project_key, "summary": summary[:255], "description": description}
    if starts:
        info["startDate"] = _iso(min(starts))
    if ends:
        info["finishDate"] = _iso(max(ends))
    if plan_key:
        info["testPlanKey"] = plan_key
    if environment:
        info["testEnvironments"] = [environment]
    return {
        "info": info,
        "tests": [
            {
                "testKey": key,
                "start": _iso(test.start),
                "finish": _iso(test.end),
                "status": test.status,
                "comment": run_comment(test),
            }
            for test, key in zip(tests, keys)
        ],
    }


def test_description(test):
    parts = [test.documentation.strip()] if test.documentation.strip() else []
    parts.append(f"Automated Robot Framework test: {test.suite_longname} / {test.name}")
    parts.append("Managed by xray_publisher: the definition is updated from the Robot test on every CI run.")
    return "\n\n".join(parts)


def test_labels(test, project_key):
    """Identity label, robot-framework, and the Robot tags (spaces made Jira-safe); not the key tag."""
    labels = [test.identity_label, "robot-framework"]
    key = test.key_from_tags(project_key)
    for tag in test.tags:
        if key and tag.upper() == key:
            continue
        label = re.sub(r"\s+", "-", tag.strip())
        if label and label not in labels:
            labels.append(label)
    return labels


def evidence_name(key):
    return f"{key}-robot-log.html"


class Publisher:
    def __init__(self, client, project_key, log=print, jira=None):
        self.client = client
        self.project = project_key
        self.log = log
        self.jira = jira  # JiraClient for the report attachments; None skips them (unit tests)

    def publish(self, output_xml, test_set, plan, summary, description, environment=None):
        output_xml = Path(output_xml)
        tests = read_output(output_xml)
        if not tests:
            raise ValueError(f"No tests in {output_xml}")
        self.log(f"{len(tests)} Robot tests in {output_xml}")
        skipped = [t for t in tests if t.skipped_by_option]
        tests = [t for t in tests if not t.skipped_by_option]
        if skipped:
            self.log(f"{len(skipped)} tests were skipped with --skip (a service failed its health check): "
                     "not published")
        if not tests:
            self.log("No tests ran: nothing published to Xray")
            return {"testExecution": None, "testPlan": None, "testSet": None, "tests": [], "untagged": [],
                    "skipped": len(skipped)}

        issues = self.sync_tests(tests)
        ids = [i["issueId"] for i in issues]
        keys = [i["key"] for i in issues]

        set_key = self.ensure_container("Test Set", test_set, ids)
        plan_key = self.ensure_container("Test Plan", plan, ids)

        payload = build_import_payload(self.project, tests, keys, summary, description, plan_key, environment)
        execution = self.client.import_execution(payload)
        exec_key = execution.get("key")
        self.log(f"Test Execution {exec_key} created in Test Plan {plan_key}")
        result = {"testExecution": exec_key, "testPlan": plan_key, "testSet": set_key, "tests": keys,
                  "untagged": self.untagged(tests, keys), "skipped": len(skipped)}

        self.attach_evidence(output_xml, tests, issues, execution["id"])
        if self.jira is not None:
            self.attach_reports(output_xml.parent, exec_key)
        return result

    # --- Tests -----------------------------------------------------------------------------------

    def sync_tests(self, tests):
        tag_keys = [t.key_from_tags(self.project) for t in tests]
        found_by_key = self._lookup("key", [k for k in tag_keys if k])
        found_by_label = self._lookup("labels", [t.identity_label for t, k in zip(tests, tag_keys) if not k])

        issues, created, updated = [], 0, 0
        for test, key in zip(tests, tag_keys):
            definition = test.definition()
            if key:
                existing = found_by_key.get(key)
                if not existing:
                    raise ValueError(f"Robot test '{test.name}' is tagged {key}, but {key} is not an Xray Test "
                                     f"in project {self.project}.")
            else:
                existing = found_by_label.get(test.identity_label)

            if existing is None:
                issues.append(self._create(test))
                created += 1
                continue

            changed = False
            if (existing.get("testType") or {}).get("name") != TEST_TYPE:
                # e.g. Manual tests from earlier runs: drop their steps, then make them Robot tests
                if existing.get("steps"):
                    self.client.remove_all_steps(existing["issueId"])
                self.client.set_test_type(existing["issueId"], TEST_TYPE)
                changed = True
            if changed or _clean(existing.get("unstructured")) != _clean(definition):
                self.client.set_definition(existing["issueId"], definition)
                changed = True
            updated += changed
            issues.append({"issueId": existing["issueId"], "key": existing["jira"]["key"]})

        self.log(f"Tests: {created} created, {updated} updated, {len(tests) - created - updated} unchanged")
        return issues

    def _create(self, test):
        new, warnings = self.client.create_test(self.project, test.name[:255], test_description(test),
                                                test_labels(test, self.project), TEST_TYPE, test.definition())
        for w in warnings:
            self.log(f"  warning creating '{test.name}': {w}")
        return {"issueId": new["issueId"], "key": new["jira"]["key"]}

    def plan_creation(self, tests):
        """For xray-create: what each untagged test needs, without changing anything.
        Returns [(test, existing issue or None)] for the tests without a key tag."""
        untagged = [t for t in tests if not t.key_from_tags(self.project)]
        found = self._lookup("labels", [t.identity_label for t in untagged])
        return [(t, found.get(t.identity_label)) for t in untagged]

    def create_tests(self, plan, test_set):
        """For xray-create: create the planned tests that Xray does not have, and put every planned test in
        the suite's Test Set. Returns {test name: key} for all of them."""
        keys, issue_ids = {}, []
        for test, existing in plan:
            issue = {"issueId": existing["issueId"], "key": existing["jira"]["key"]} if existing else self._create(test)
            keys[test.name] = issue["key"]
            issue_ids.append(issue["issueId"])
        if issue_ids:
            self.ensure_container("Test Set", test_set, issue_ids)
        return keys

    def untagged(self, tests, keys):
        """Tests linked only by their identity label: list them so their key can be added as a tag."""
        missing = [{"test": t.name, "key": k, "file": t.relative_source}
                   for t, k in zip(tests, keys) if not t.key_from_tags(self.project)]
        if missing:
            self.log(f"{len(missing)} tests have no Xray key tag yet. Add these tags (or run "
                     f".\\run.ps1 xray-tags <suite> locally and commit the change):")
            for m in missing:
                self.log(f"  {m['key']:<12} {m['test']}  ({m['file']})")
        return missing

    def _lookup(self, field, values):
        """Existing Tests whose key or identity label is in values, as {value: test}."""
        found = {}
        for i in range(0, len(values), CHUNK):
            chunk = values[i:i + CHUNK]
            quoted = ", ".join(f'"{v}"' for v in chunk)
            for test in self.client.find_tests(f'project = "{self.project}" AND {field} in ({quoted})'):
                jira = test["jira"]
                candidates = [jira["key"]] if field == "key" else (jira.get("labels") or [])
                for value in candidates:
                    if value in chunk:
                        if value in found and found[value]["issueId"] != test["issueId"]:
                            self.log(f"  warning: {value} matches both {found[value]['jira']['key']} and "
                                     f"{jira['key']}: using {found[value]['jira']['key']}")
                            continue
                        found[value] = test
        return found

    # --- Test Sets and Test Plans ----------------------------------------------------------------

    def ensure_container(self, kind, name, test_issue_ids):
        """Find a Test Set or Test Plan by exact name, create it if missing, and add the tests to it."""
        finder = self.client.find_test_sets if kind == "Test Set" else self.client.find_test_plans
        words = " ".join(re.findall(r"[A-Za-z0-9]+", name))
        candidates = finder(f'project = "{self.project}" AND summary ~ "{words}"') if words else []
        matches = [c for c in candidates if (c["jira"].get("summary") or "").strip() == name.strip()]
        if len(matches) > 1:
            self.log(f"  warning: {len(matches)} {kind}s are named '{name}': using {matches[0]['jira']['key']}")

        if matches:
            issue = matches[0]
            add = self.client.add_tests_to_test_set if kind == "Test Set" else self.client.add_tests_to_test_plan
            added = 0
            for i in range(0, len(test_issue_ids), CHUNK):
                result = add(issue["issueId"], test_issue_ids[i:i + CHUNK]) or {}
                added += len(result.get("addedTests") or [])
            key = issue["jira"]["key"]
            self.log(f"{kind} {key} '{name}': {added} tests added")
            return key

        create = self.client.create_test_set if kind == "Test Set" else self.client.create_test_plan
        description = "Created by xray_publisher from Jenkins."
        issue, warnings = create(self.project, name, test_issue_ids, description)
        for w in warnings:
            self.log(f"  warning creating {kind} '{name}': {w}")
        key = issue["jira"]["key"]
        self.log(f"{kind} {key} '{name}' created with {len(test_issue_ids)} tests")
        return key

    # --- Robot logs and reports ------------------------------------------------------------------

    def attach_evidence(self, output_xml, tests, issues, execution_issue_id):
        """A log.html of just that test on each test run."""
        runs = self.wait_for_test_runs(execution_issue_id, issues)
        with tempfile.TemporaryDirectory(prefix="xray-evidence-") as tmp:
            for test, issue in zip(tests, issues):
                run_id = runs[issue["issueId"]]
                log = single_test_log(output_xml, test.robot_id, Path(tmp) / evidence_name(issue["key"]))
                data = base64.b64encode(log.read_bytes()).decode("ascii")
                self.client.add_evidence(run_id, log.name, "text/html", data)
        self.log(f"Evidence: a Robot log attached to each of the {len(tests)} test runs")

    def wait_for_test_runs(self, execution_issue_id, issues):
        """The Test Execution's runs, as {test issue id: run id}, once Xray has created one for every test.
        Asking again only reads, so it is safe to repeat."""
        runs = self.client.find_test_runs(execution_issue_id)
        for wait in RUN_WAITS:
            missing = [i["key"] for i in issues if i["issueId"] not in runs]
            if not missing:
                return runs
            self.log(f"Xray has not created the test runs for {len(missing)} tests yet: asking again in {wait} s")
            time.sleep(wait)
            runs = self.client.find_test_runs(execution_issue_id)
        missing = [i["key"] for i in issues if i["issueId"] not in runs]
        if missing:
            raise ValueError(f"Xray has not created test runs for {', '.join(missing)} in the new Test Execution "
                             f"{sum(RUN_WAITS)} s after the import: the results are in Xray, but without the "
                             "per-test logs and report attachments")
        return runs

    def attach_reports(self, results_dir, exec_key):
        """The run's full Robot report, log and output.xml on the Test Execution issue."""
        paths = [Path(results_dir) / name for name in REPORT_FILES if (Path(results_dir) / name).exists()]
        if not paths:
            raise FileNotFoundError(f"No Robot report files in {results_dir}")
        names = self.jira.attach(exec_key, paths)
        self.log(f"Attached to {exec_key}: {', '.join(names)}")


def dry_run(output_xml, project_key, test_set, plan, summary, description, environment=None):
    """Everything publish would send, without contacting Xray: test keys are shown as placeholders."""
    output_xml = Path(output_xml)
    tests = read_output(output_xml)
    keys = [t.key_from_tags(project_key) or f"<{t.identity_label}>" for t in tests]
    return {
        "note": "Dry run: nothing was sent to Xray. Keys in <...> are tests found or created by identity label.",
        "project": project_key,
        "testSet": test_set,
        "testPlan": plan,
        "tests": [
            {"summary": t.name, "key": k, "testType": TEST_TYPE, "labels": test_labels(t, project_key),
             "description": test_description(t), "definition": t.definition(),
             "evidence": evidence_name(k)}
            for t, k in zip(tests, keys)
        ],
        "import": build_import_payload(project_key, tests, keys, summary, description, "<test plan>", environment),
        "testExecutionAttachments": [name for name in REPORT_FILES if (output_xml.parent / name).exists()],
        "untagged": [t.name for t in tests if not t.key_from_tags(project_key)],
    }


def _clean(text):
    return (text or "").replace("\r\n", "\n").strip()


def _iso(value):
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else None
