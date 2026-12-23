"""
Publishes one Robot Framework run to Xray:

1. find each Robot test's Xray Test: by a Jira key tag on the Robot test (e.g. SCRUM-25), else by its
   identity label (rf-<suite file>-<test name>-<hash>); create it as a Manual test if there is none
2. keep each Test's steps in line with the Robot keywords (rewritten only when they changed)
3. make sure the Tests are in the suite's Test Set (found by exact name, created if missing)
4. make sure the Test Plan exists (found by exact name, created if missing) and contains the Tests
5. import the results as a new Test Execution inside that Test Plan, with a status for every step
"""

import re
from datetime import datetime

from .robot_results import read_output

CHUNK = 50  # issues per JQL "in (...)" clause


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
                "comment": test.message or f"Robot Framework: {test.suite_name} / {test.name}",
                "steps": [{"status": r.status, "actualResult": r.actual_result} for r in test.step_results],
            }
            for test, key in zip(tests, keys)
        ],
    }


def test_description(test):
    parts = [test.documentation.strip()] if test.documentation.strip() else []
    parts.append(f"Automated Robot Framework test: {test.suite_name} / {test.name}")
    parts.append("Managed by xray_publisher: steps are updated from the Robot keywords on every CI run.")
    return "\n\n".join(parts)


def test_labels(test, project_key):
    labels = [test.identity_label, "robot-framework"]
    key = test.key_from_tags(project_key)
    for tag in test.tags:
        if key and tag.upper() == key:
            continue
        label = re.sub(r"\s+", "-", tag.strip())
        if label and label not in labels:
            labels.append(label)
    return labels


class Publisher:
    def __init__(self, client, project_key, log=print):
        self.client = client
        self.project = project_key
        self.log = log

    def publish(self, output_xml, test_set, plan, summary, description, environment=None):
        tests = read_output(output_xml)
        if not tests:
            raise ValueError(f"No tests in {output_xml}")
        self.log(f"{len(tests)} Robot tests in {output_xml}")

        issues = self.sync_tests(tests)
        ids = [i["issueId"] for i in issues]
        keys = [i["key"] for i in issues]

        set_key = self.ensure_container("Test Set", test_set, ids)
        plan_key = self.ensure_container("Test Plan", plan, ids)

        payload = build_import_payload(self.project, tests, keys, summary, description, plan_key, environment)
        result = self.client.import_execution(payload)
        self.log(f"Test Execution {result.get('key')} created in Test Plan {plan_key}")
        return {"testExecution": result.get("key"), "testPlan": plan_key, "testSet": set_key, "tests": keys}

    # --- Tests -----------------------------------------------------------------------------------

    def sync_tests(self, tests):
        tag_keys = [t.key_from_tags(self.project) for t in tests]
        found_by_key = self._lookup("key", [k for k in tag_keys if k])
        found_by_label = self._lookup("labels", [t.identity_label for t, k in zip(tests, tag_keys) if not k])

        issues, created, updated = [], 0, 0
        for test, key in zip(tests, tag_keys):
            steps = [s.definition() for s in test.steps]
            if key:
                existing = found_by_key.get(key)
                if not existing:
                    raise ValueError(f"Robot test '{test.name}' is tagged {key}, but {key} is not an Xray Test "
                                     f"in project {self.project}.")
            else:
                existing = found_by_label.get(test.identity_label)

            if existing is None:
                new, warnings = self.client.create_test(self.project, test.name[:255], test_description(test),
                                                        test_labels(test, self.project), steps)
                for w in warnings:
                    self.log(f"  warning creating '{test.name}': {w}")
                issues.append({"issueId": new["issueId"], "key": new["jira"]["key"]})
                created += 1
                continue

            changed = False
            if (existing.get("testType") or {}).get("name") != "Manual":
                self.client.set_test_type(existing["issueId"], "Manual")
                changed = True
            if _normalize(existing.get("steps")) != _normalize(steps):
                self.client.replace_steps(existing["issueId"], steps)
                changed = True
            updated += changed
            issues.append({"issueId": existing["issueId"], "key": existing["jira"]["key"]})

        self.log(f"Tests: {created} created, {updated} updated, {len(tests) - created - updated} unchanged")
        return issues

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


def dry_run(output_xml, project_key, test_set, plan, summary, description, environment=None):
    """Everything publish would send, without contacting Xray: test keys are shown as placeholders."""
    tests = read_output(output_xml)
    keys = [t.key_from_tags(project_key) or f"<{t.identity_label}>" for t in tests]
    return {
        "note": "Dry run: nothing was sent to Xray. Keys in <...> are tests found or created by identity label.",
        "project": project_key,
        "testSet": test_set,
        "testPlan": plan,
        "tests": [
            {"summary": t.name, "key": k, "labels": test_labels(t, project_key), "description": test_description(t),
             "steps": [s.definition() for s in t.steps]}
            for t, k in zip(tests, keys)
        ],
        "import": build_import_payload(project_key, tests, keys, summary, description, "<test plan>", environment),
    }


def _normalize(steps):
    def clean(value):
        return (value or "").replace("\r\n", "\n").strip()
    return [(clean(s.get("action")), clean(s.get("data")), clean(s.get("result"))) for s in (steps or [])]


def _iso(value):
    return value.isoformat(timespec="seconds") if isinstance(value, datetime) else None
