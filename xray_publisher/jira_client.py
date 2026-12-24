"""
Jira Cloud REST, only to attach the run's Robot reports to its Test Execution issue. The Xray API key cannot
attach files to Jira issues, so this uses a Jira API token: JIRA_USER (the Jira login email) and
JIRA_API_TOKEN, from the Jenkins credential jira-api.
"""

import mimetypes
import os

import requests


class JiraError(RuntimeError):
    pass


def load_jira_credentials():
    user, token = os.environ.get("JIRA_USER"), os.environ.get("JIRA_API_TOKEN")
    if not user or not token:
        raise JiraError("No Jira credentials: JIRA_USER and JIRA_API_TOKEN must be set (in Jenkins, the "
                        "jira-api credential) to attach the Robot reports to the Test Execution.")
    return user, token


class JiraClient:
    def __init__(self, user, token, base_url=None, timeout=120):
        self.base_url = (base_url or os.environ.get("JIRA_BASE_URL") or "").rstrip("/")
        self.auth = (user, token)
        self.timeout = timeout

    def attach(self, issue_key, paths):
        """Attach files to an issue. Returns the attached file names."""
        if not self.base_url:
            raise JiraError("Jira site unknown: set JIRA_BASE_URL, e.g. https://<your-site>.atlassian.net")
        files = []
        try:
            for path in paths:
                mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
                files.append(("file", (path.name, open(path, "rb"), mime)))
            response = requests.post(f"{self.base_url}/rest/api/3/issue/{issue_key}/attachments",
                                     auth=self.auth, files=files, timeout=self.timeout,
                                     headers={"X-Atlassian-Token": "no-check", "Accept": "application/json"})
        finally:
            for _, (_, handle, _) in files:
                handle.close()
        if response.status_code == 401:
            raise JiraError("Jira rejected the credentials (HTTP 401): check the jira-api credential's email "
                            "and API token, and that the token has not expired.")
        if response.status_code != 200:
            raise JiraError(f"Attaching to {issue_key} failed (HTTP {response.status_code}): {response.text[:500]}")
        return [a.get("filename") for a in response.json()]
