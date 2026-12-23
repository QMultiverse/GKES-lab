# Jenkins pipelines → Xray

Four pipelines, one per suite. Each runs its Robot suite and publishes the results to Xray (Jira project `SCRUM`):

| Job (suggested name) | Script path | Xray Test Set | Docker |
|---|---|---|---|
| `lab-grpc` | `jenkins/Jenkinsfile.grpc` | gRPC service | no |
| `lab-kafka` | `jenkins/Jenkinsfile.kafka` | Kafka pipeline | yes |
| `lab-es` | `jenkins/Jenkinsfile.es` | Elasticsearch | yes |
| `lab-e2e` | `jenkins/Jenkinsfile.e2e` | End to end | yes |

Every build: **Setup → Test → Robot report → Publish to Xray → Cleanup** (`jenkins/lab-pipeline.groovy`).

In Xray, each build:
- creates or updates the suite's tests as **Manual** tests whose steps are the Robot keywords
- adds them to the suite's **Test Set** (created on first use)
- creates a **Test Execution** with a pass/fail per test and per step, inside the **Test Plan** named by the
  `TEST_PLAN` parameter (default `Regression`: reused if it exists, created if not)

Failed tests make the build **UNSTABLE** and are still published. Only Jenkins publishes: on a developer
machine `xray_publisher publish` refuses to upload; use `.\run.ps1 xray-preview <suite>` to see what would be sent.

## One-time setup

### 1. Jenkins on this Windows machine
The suites need Docker Desktop, Python 3.13 and `localhost` access to the containers, so the build runs on
this Windows machine.

1. Install Java 21 (e.g. Eclipse Temurin) and Jenkins LTS for Windows (jenkins.io/download).
2. **Run Jenkins as your own Windows user**, not *Local System*: in the installer choose "Run service as
   local or domain user". The service then sees Docker Desktop and your Python install.
3. Open http://localhost:8080, unlock it, install the suggested plugins, then also install:
   **Robot Framework** (Manage Jenkins → Plugins).
4. Manage Jenkins → Nodes → Built-In Node → Configure: set **Labels** to `lab-windows` and
   **Number of executors** to `1`. One executor keeps the suites from running at the same time: they share
   the Docker containers and the gRPC port.

### 2. Xray credentials
Manage Jenkins → Credentials → System → Global → **Add credentials**:
- Kind: **Username with password**
- Username: the Xray API key's **Client ID**; Password: its **Client Secret**
- ID: **`xray-cloud-api`**

Optional global environment variables (Manage Jenkins → System → Global properties):
- `XRAY_PROJECT_KEY` (default `SCRUM`)
- `JIRA_BASE_URL` = `https://<your-site>.atlassian.net`, to print links to the Test Execution
- `XRAY_BASE_URL`, only if your Xray uses a regional host

### 3. Let Jenkins show the Robot reports
Jenkins blocks the JavaScript in Robot's `report.html`. For this lab, run this in Manage Jenkins → Script
Console (it lasts until Jenkins restarts):
```groovy
System.setProperty("hudson.model.DirectoryBrowserSupport.CSP", "sandbox allow-scripts; default-src 'none'; img-src 'self' data: ; style-src 'self' 'unsafe-inline' data: ; script-src 'self' 'unsafe-inline' 'unsafe-eval' ;")
```

### 4. The repository
Jenkins checks the code out from git, so this folder must be a git repository that Jenkins can reach
(e.g. on GitHub). Keep `results/`, `.venv/` and any credentials out of it.

### 5. The four jobs
For each row of the table: New Item → name → **Pipeline** → Pipeline section: **Pipeline script from SCM**,
Git, the repository URL (and credentials if private), branch `*/main`, **Script Path** as in the table.

Build each job once with **Build Now**. The first build also registers the parameters (`TEST_PLAN`,
`TEST_ENVIRONMENT`, `PUBLISH_TO_XRAY`, `STOP_DOCKER`); later builds offer **Build with Parameters**.

## Parameters

| Parameter | Default | Meaning |
|---|---|---|
| `TEST_PLAN` | `Regression` | Test Plan name. Use one per release or sprint, e.g. `Regression - Sprint 1` |
| `TEST_ENVIRONMENT` | `jenkins` | Xray test environment on the Test Execution |
| `PUBLISH_TO_XRAY` | on | Turn off to run the tests without publishing |
| `STOP_DOCKER` | on | Turn off to keep the containers running between builds (faster) |

## Linking a Robot test to a specific Xray test
Tests are matched to their Xray Test by a label the publisher adds (`rf-<suite file>-<test name>-<hash>`), so
renaming a Robot test creates a new Xray Test. To link a test to an existing Xray Test explicitly, tag it
with the key, e.g. `[Tags]    SCRUM-25`.
