"""
Small client for Xray Cloud: authentication, the GraphQL API (tests, test sets, test plans, test run
evidence) and the Xray JSON results import. Query and mutation names follow the Xray Cloud GraphQL schema.
"""

import json
import os
import sys
import time
from pathlib import Path

import requests

DEFAULT_BASE_URL = "https://xray.cloud.getxray.app"
PAGE = 100  # the most Xray returns per GraphQL page

# Temporary failures (Xray's gateway or a network hiccup) are retried, but only for calls that are safe to repeat:
# reads, updates that set a value, and adding tests to a set or plan. Calls that create something (tests, Test
# Sets, Test Plans, evidence, the results import) are never repeated: if the first attempt went through and only
# its answer was lost, a second one would make a duplicate.
TEMPORARY_STATUS = {502, 503, 504}
RETRY_DELAYS = (5, 15)  # seconds before the 2nd and 3rd attempt


class XrayError(RuntimeError):
    pass


def unavailable_message(what, status=None, error=None):
    cause = f"HTTP {status}" if status else type(error).__name__ if error else "no answer"
    return f"Xray is unavailable ({cause}) for {what}: a problem on Xray's side or the network, not the " \
           f"credentials. Try the build again later."


def load_credentials():
    """XRAY_CLIENT_ID + XRAY_CLIENT_SECRET (Jenkins), else a JSON file outside the repo:
    XRAY_CREDENTIALS, default ~/.xray/credentials.json with client_id and client_secret."""
    cid, secret = os.environ.get("XRAY_CLIENT_ID"), os.environ.get("XRAY_CLIENT_SECRET")
    if cid and secret:
        return cid, secret, "environment variables"
    path = Path(os.environ.get("XRAY_CREDENTIALS") or Path.home() / ".xray" / "credentials.json")
    if not path.exists():
        raise XrayError("No Xray credentials: set XRAY_CLIENT_ID and XRAY_CLIENT_SECRET, "
                        f"or create {path} with client_id and client_secret.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not data.get("client_id") or not data.get("client_secret"):
        raise XrayError(f"{path} needs both client_id and client_secret.")
    return data["client_id"], data["client_secret"], str(path)


class XrayClient:
    def __init__(self, client_id, client_secret, base_url=None, timeout=60):
        self.base_url = (base_url or os.environ.get("XRAY_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        response = self._post("/api/v2/authenticate", {"client_id": client_id, "client_secret": client_secret},
                              "authentication", retry=True)
        if response.status_code in (400, 401, 403):
            raise XrayError(f"Xray authentication failed (HTTP {response.status_code}): check the client ID and "
                            f"secret, and that the API key has not expired.")
        if response.status_code != 200:
            raise XrayError(f"Xray authentication failed (HTTP {response.status_code}): {response.text[:300]}")
        self.session.headers["Authorization"] = f"Bearer {response.json()}"

    def _post(self, path, payload, what, retry):
        """POST to Xray. With retry, temporary failures are tried up to three times; without, they fail at once.
        Raises XrayError when Xray stays unavailable; returns the response otherwise."""
        attempts = len(RETRY_DELAYS) + 1 if retry else 1
        for attempt in range(1, attempts + 1):
            try:
                response = self.session.post(f"{self.base_url}{path}", json=payload, timeout=self.timeout)
                problem = None if response.status_code not in TEMPORARY_STATUS else \
                    unavailable_message(what, status=response.status_code)
            except (requests.ConnectionError, requests.Timeout) as error:
                problem = unavailable_message(what, error=error)
            if problem is None:
                return response
            if attempt == attempts:
                raise XrayError(problem if retry else problem + " (not repeated automatically: it could have "
                                "gone through, and repeating it could create a duplicate)")
            delay = RETRY_DELAYS[attempt - 1]
            print(f"  {problem.split(':')[0]}: trying again in {delay} s (attempt {attempt + 1} of {attempts})",
                  file=sys.stderr, flush=True)
            time.sleep(delay)

    # --- GraphQL ---------------------------------------------------------------------------------

    def graphql(self, query, variables=None, retry=False):
        """retry: only for queries and for mutations that are safe to repeat (see TEMPORARY_STATUS)."""
        response = self._post("/api/v2/graphql", {"query": query, "variables": variables or {}},
                              "a GraphQL call", retry)
        if response.status_code != 200:
            raise XrayError(f"Xray GraphQL call failed (HTTP {response.status_code}): {response.text[:500]}")
        body = response.json()
        if body.get("errors"):
            raise XrayError("Xray GraphQL error: " + "; ".join(e.get("message", str(e)) for e in body["errors"]))
        return body["data"]

    def _paged(self, field, query, jql):
        results, start = [], 0
        while True:
            page = self.graphql(query, {"jql": jql, "limit": PAGE, "start": start}, retry=True)[field]
            results += page["results"]
            start += len(page["results"])
            if not page["results"] or start >= page["total"]:
                return results

    def find_tests(self, jql):
        return self._paged("getTests", """
            query($jql: String, $limit: Int!, $start: Int) {
              getTests(jql: $jql, limit: $limit, start: $start) {
                total
                results { issueId testType { name kind } unstructured steps { id }
                          jira(fields: ["key", "summary", "labels"]) }
              }
            }""", jql)

    def find_test_sets(self, jql):
        return self._paged("getTestSets", """
            query($jql: String, $limit: Int!, $start: Int) {
              getTestSets(jql: $jql, limit: $limit, start: $start) {
                total results { issueId jira(fields: ["key", "summary"]) }
              }
            }""", jql)

    def find_test_plans(self, jql):
        return self._paged("getTestPlans", """
            query($jql: String, $limit: Int!, $start: Int) {
              getTestPlans(jql: $jql, limit: $limit, start: $start) {
                total results { issueId jira(fields: ["key", "summary"]) }
              }
            }""", jql)

    def create_test(self, project_key, summary, description, labels, test_type, definition):
        """A test of an unstructured (automated) type, such as Robot, with definition as its text."""
        data = self.graphql("""
            mutation($type: String, $definition: String, $jira: JSON!) {
              createTest(testType: { name: $type }, unstructured: $definition, jira: $jira) {
                test { issueId jira(fields: ["key"]) }
                warnings
              }
            }""", {"type": test_type, "definition": definition, "jira": {"fields": {
                "summary": summary, "description": description,
                "project": {"key": project_key}, "labels": labels}}})["createTest"]
        return data["test"], data.get("warnings") or []

    def set_test_type(self, issue_id, name):
        self.graphql("""
            mutation($issueId: String!, $name: String) {
              updateTestType(issueId: $issueId, testType: { name: $name }) { issueId }
            }""", {"issueId": issue_id, "name": name}, retry=True)

    def remove_all_steps(self, issue_id):
        self.graphql("mutation($issueId: String!) { removeAllTestSteps(issueId: $issueId) }", {"issueId": issue_id},
                     retry=True)

    def set_definition(self, issue_id, definition):
        self.graphql("""
            mutation($issueId: String!, $definition: String!) {
              updateUnstructuredTestDefinition(issueId: $issueId, unstructured: $definition) { issueId }
            }""", {"issueId": issue_id, "definition": definition}, retry=True)

    def create_test_set(self, project_key, summary, test_issue_ids, description=""):
        data = self.graphql("""
            mutation($ids: [String], $jira: JSON!) {
              createTestSet(testIssueIds: $ids, jira: $jira) { testSet { issueId jira(fields: ["key"]) } warnings }
            }""", {"ids": test_issue_ids, "jira": {"fields": {
                "summary": summary, "description": description, "project": {"key": project_key}}}})["createTestSet"]
        return data["testSet"], data.get("warnings") or []

    def add_tests_to_test_set(self, issue_id, test_issue_ids):
        return self.graphql("""
            mutation($issueId: String!, $ids: [String]!) {
              addTestsToTestSet(issueId: $issueId, testIssueIds: $ids) { addedTests warning }
            }""", {"issueId": issue_id, "ids": test_issue_ids}, retry=True)["addTestsToTestSet"]

    def create_test_plan(self, project_key, summary, test_issue_ids, description=""):
        data = self.graphql("""
            mutation($ids: [String], $jira: JSON!) {
              createTestPlan(testIssueIds: $ids, jira: $jira) { testPlan { issueId jira(fields: ["key"]) } warnings }
            }""", {"ids": test_issue_ids, "jira": {"fields": {
                "summary": summary, "description": description, "project": {"key": project_key}}}})["createTestPlan"]
        return data["testPlan"], data.get("warnings") or []

    def add_tests_to_test_plan(self, issue_id, test_issue_ids):
        return self.graphql("""
            mutation($issueId: String!, $ids: [String]!) {
              addTestsToTestPlan(issueId: $issueId, testIssueIds: $ids) { addedTests warning }
            }""", {"issueId": issue_id, "ids": test_issue_ids}, retry=True)["addTestsToTestPlan"]

    # --- Test runs -------------------------------------------------------------------------------

    def find_test_runs(self, test_execution_issue_id):
        """The runs in a Test Execution, as {test issue id: run id}."""
        runs, start = {}, 0
        while True:
            page = self.graphql("""
                query($ids: [String], $limit: Int!, $start: Int) {
                  getTestRuns(testExecIssueIds: $ids, limit: $limit, start: $start) {
                    total results { id test { issueId } }
                  }
                }""", {"ids": [test_execution_issue_id], "limit": PAGE, "start": start}, retry=True)["getTestRuns"]
            runs.update({r["test"]["issueId"]: r["id"] for r in page["results"]})
            start += len(page["results"])
            if not page["results"] or start >= page["total"]:
                return runs

    def add_evidence(self, test_run_id, filename, mime_type, data_base64):
        self.graphql("""
            mutation($id: String!, $evidence: [AttachmentDataInput]!) {
              addEvidenceToTestRun(id: $id, evidence: $evidence) { addedEvidence warnings }
            }""", {"id": test_run_id, "evidence": [{"filename": filename, "mimeType": mime_type, "data": data_base64}]})

    # --- Results import --------------------------------------------------------------------------

    def import_execution(self, payload):
        """Xray JSON format: creates a Test Execution with the results. Returns {id, key, self}
        (self goes through Atlassian's API gateway, not the Jira site: see jira_client)."""
        response = self._post("/api/v2/import/execution", payload, "the results import", retry=False)
        if response.status_code != 200:
            raise XrayError(f"Xray results import failed (HTTP {response.status_code}): {response.text[:1000]}")
        return response.json()
