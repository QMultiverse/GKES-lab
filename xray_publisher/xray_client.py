"""
Small client for Xray Cloud: authentication, the GraphQL API (tests, test sets, test plans) and the
Xray JSON results import. Query and mutation names follow the Xray Cloud GraphQL schema.
"""

import json
import os
from pathlib import Path

import requests

DEFAULT_BASE_URL = "https://xray.cloud.getxray.app"
PAGE = 100  # the most Xray returns per GraphQL page


class XrayError(RuntimeError):
    pass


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
        response = self.session.post(f"{self.base_url}/api/v2/authenticate", timeout=timeout,
                                     json={"client_id": client_id, "client_secret": client_secret})
        if response.status_code != 200:
            raise XrayError(f"Xray authentication failed (HTTP {response.status_code}): check the client ID and "
                            f"secret, and that the API key has not expired. {response.text[:300]}")
        self.session.headers["Authorization"] = f"Bearer {response.json()}"

    # --- GraphQL ---------------------------------------------------------------------------------

    def graphql(self, query, variables=None):
        response = self.session.post(f"{self.base_url}/api/v2/graphql", timeout=self.timeout,
                                     json={"query": query, "variables": variables or {}})
        if response.status_code != 200:
            raise XrayError(f"Xray GraphQL call failed (HTTP {response.status_code}): {response.text[:500]}")
        body = response.json()
        if body.get("errors"):
            raise XrayError("Xray GraphQL error: " + "; ".join(e.get("message", str(e)) for e in body["errors"]))
        return body["data"]

    def _paged(self, field, query, jql):
        results, start = [], 0
        while True:
            page = self.graphql(query, {"jql": jql, "limit": PAGE, "start": start})[field]
            results += page["results"]
            start += len(page["results"])
            if not page["results"] or start >= page["total"]:
                return results

    def find_tests(self, jql):
        return self._paged("getTests", """
            query($jql: String, $limit: Int!, $start: Int) {
              getTests(jql: $jql, limit: $limit, start: $start) {
                total
                results { issueId testType { name } steps { id action data result }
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

    def create_test(self, project_key, summary, description, labels, steps):
        data = self.graphql("""
            mutation($steps: [CreateStepInput], $jira: JSON!) {
              createTest(testType: { name: "Manual" }, steps: $steps, jira: $jira) {
                test { issueId jira(fields: ["key"]) }
                warnings
              }
            }""", {"steps": steps, "jira": {"fields": {
                "summary": summary, "description": description,
                "project": {"key": project_key}, "labels": labels}}})["createTest"]
        return data["test"], data.get("warnings") or []

    def set_test_type(self, issue_id, name):
        self.graphql("""
            mutation($issueId: String!, $name: String) {
              updateTestType(issueId: $issueId, testType: { name: $name }) { issueId }
            }""", {"issueId": issue_id, "name": name})

    def replace_steps(self, issue_id, steps):
        self.graphql("mutation($issueId: String!) { removeAllTestSteps(issueId: $issueId) }", {"issueId": issue_id})
        for step in steps:
            self.graphql("""
                mutation($issueId: String!, $step: CreateStepInput!) {
                  addTestStep(issueId: $issueId, step: $step) { id }
                }""", {"issueId": issue_id, "step": step})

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
            }""", {"issueId": issue_id, "ids": test_issue_ids})["addTestsToTestSet"]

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
            }""", {"issueId": issue_id, "ids": test_issue_ids})["addTestsToTestPlan"]

    # --- Results import --------------------------------------------------------------------------

    def import_execution(self, payload):
        """Xray JSON format: creates a Test Execution with the results. Returns {id, key, self}."""
        response = self.session.post(f"{self.base_url}/api/v2/import/execution", json=payload, timeout=self.timeout)
        if response.status_code != 200:
            raise XrayError(f"Xray results import failed (HTTP {response.status_code}): {response.text[:1000]}")
        return response.json()
