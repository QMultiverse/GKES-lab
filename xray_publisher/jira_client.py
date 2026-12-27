"""
Jira Cloud REST, only to attach the run's Robot reports to its Test Execution issue, and to add the build's
"ML insights" section to it as a comment (stage 3). The Xray API key cannot
attach files to Jira issues, so this uses a Jira API token: JIRA_USER (the Jira login email) and
JIRA_API_TOKEN, from the Jenkins credential jira-api, on the site JIRA_BASE_URL (a Jenkins global variable,
e.g. https://<your-site>.atlassian.net). Xray's answers do not name the site, so it must be configured.
"""

import mimetypes
import os

import requests


class JiraError(RuntimeError):
    pass


def jira_from_environment():
    """A JiraClient from JIRA_BASE_URL, JIRA_USER and JIRA_API_TOKEN; all three are required."""
    base_url = os.environ.get("JIRA_BASE_URL", "").strip().rstrip("/")
    user, token = os.environ.get("JIRA_USER"), os.environ.get("JIRA_API_TOKEN")
    if not base_url:
        raise JiraError("JIRA_BASE_URL is not set: add it in Jenkins (Manage Jenkins -> System -> Global "
                        "properties -> Environment variables), e.g. https://<your-site>.atlassian.net")
    if not base_url.startswith("https://"):
        raise JiraError(f"JIRA_BASE_URL must be the site's https address, e.g. https://<your-site>.atlassian.net "
                        f"(it is '{base_url}')")
    if not user or not token:
        raise JiraError("No Jira credentials: JIRA_USER and JIRA_API_TOKEN must be set (in Jenkins, the "
                        "jira-api credential) to attach the Robot reports to the Test Execution.")
    return JiraClient(base_url, user, token)


class JiraClient:
    def __init__(self, base_url, user, token, timeout=120):
        self.base_url = base_url.rstrip("/")
        self.auth = (user, token)
        self.timeout = timeout

    def attach(self, issue_key, paths):
        """Attach files to an issue. Returns the attached file names."""
        files = []
        try:
            for path in paths:
                mime = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
                files.append(("file", (path.name, open(path, "rb"), mime)))
            response = requests.post(f"{self.base_url}/rest/api/3/issue/{issue_key}/attachments",
                                     auth=self.auth, files=files, timeout=self.timeout,
                                     headers={"X-Atlassian-Token": "no-check", "Accept": "application/json"})
        except (requests.ConnectionError, requests.Timeout) as error:
            raise JiraError(f"Jira is unavailable ({type(error).__name__}) for attaching to {issue_key}: not "
                            "repeated automatically, as the files could be attached twice. The results are in "
                            "Xray; try the build again later.") from error
        finally:
            for _, (_, handle, _) in files:
                handle.close()
        if response.status_code in (502, 503, 504):
            raise JiraError(f"Jira is unavailable (HTTP {response.status_code}) for attaching to {issue_key}: a "
                            "problem on Atlassian's side, not the credentials. The results are in Xray; try the "
                            "build again later.")
        if response.status_code == 401:
            raise JiraError("Jira rejected the credentials (HTTP 401): check the jira-api credential's email "
                            "and API token, and that the token has not expired.")
        if response.status_code != 200:
            raise JiraError(f"Attaching to {issue_key} failed (HTTP {response.status_code}): {response.text[:500]}")
        return [a.get("filename") for a in response.json()]

    def comment(self, issue_key, body):
        """Add a comment (Atlassian document format) to an issue. Returns the comment's id."""
        try:
            response = requests.post(f"{self.base_url}/rest/api/3/issue/{issue_key}/comment", auth=self.auth,
                                     json={"body": body}, timeout=self.timeout,
                                     headers={"Accept": "application/json"})
        except (requests.ConnectionError, requests.Timeout) as error:
            raise JiraError(f"Jira is unavailable ({type(error).__name__}) for commenting on {issue_key}: not "
                            "repeated automatically, as the comment could be added twice.") from error
        if response.status_code == 401:
            raise JiraError("Jira rejected the credentials (HTTP 401): check the jira-api credential's email "
                            "and API token, and that the token has not expired.")
        if response.status_code != 201:
            raise JiraError(f"Commenting on {issue_key} failed (HTTP {response.status_code}): {response.text[:500]}")
        return response.json().get("id")
