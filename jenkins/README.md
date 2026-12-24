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

### 1. The Jenkins controller, in Docker
The controller (web UI, jobs, history, credentials) runs from `jenkins/docker-compose.yml`, on port **8090**:

```powershell
docker compose -f jenkins/docker-compose.yml up -d
```

Its data is kept in the Docker volume `jenkins_home`, so stopping, recreating or upgrading the container keeps
everything. It is a separate compose project from the lab's stack, so `.\run.ps1 down` and `.\run.ps1 clean`
never touch it. The compose file also lets Jenkins show Robot's `report.html` and `log.html`.

1. Open http://localhost:8090. Unlock it with the password from
   `docker exec lab-jenkins cat /var/jenkins_home/secrets/initialAdminPassword`.
2. Install the suggested plugins, create your admin user, and keep `http://localhost:8090/` as the Jenkins URL.
3. Manage Jenkins → Plugins → Available: install **Robot Framework**.
4. Manage Jenkins → Nodes → Built-In Node → Configure: set **Number of executors** to `0`, so no build runs
   inside the Linux container.

### 2. This PC as the build agent
The suites need Docker Desktop, Python 3.13 and `localhost` access to the lab's containers, so they run on this
Windows PC, as a Jenkins agent that runs as your own user.

1. Manage Jenkins → Nodes → **New Node**: name `lab-windows`, **Permanent Agent**.
   - Number of executors: **1** (the suites share the Docker containers and the gRPC port, so one at a time)
   - Remote root directory: `C:\jenkins-agent`
   - Labels: **`lab-windows`**
   - Usage: *Only build jobs with label expressions matching this node*
   - Launch method: **Launch agent by connecting it to the controller** (WebSocket is chosen by the
     `-webSocket` flag in the agent command below; recent Jenkins versions have no checkbox for it)
2. Save, open the node, and copy the agent's **secret** from the command it shows.
3. On this PC, start the agent (Java 21, from any folder):
   ```powershell
   New-Item -ItemType Directory -Force C:\jenkins-agent | Out-Null
   Invoke-WebRequest http://localhost:8090/jnlpJars/agent.jar -OutFile C:\jenkins-agent\agent.jar
   & "C:\Program Files\Eclipse Adoptium\jdk-21.0.13.10002-hotspot\bin\java.exe" -jar C:\jenkins-agent\agent.jar `
       -url http://localhost:8090/ -name lab-windows -webSocket -workDir C:\jenkins-agent -secret <secret>
   ```
   The node shows as connected while this runs. Builds only start while the agent is connected.

### 3. Xray credentials
Manage Jenkins → Credentials → System → Global → **Add credentials**:
- Kind: **Username with password**
- Username: the Xray API key's **Client ID**; Password: its **Client Secret**
- ID: **`xray-cloud-api`**

Optional global environment variables (Manage Jenkins → System → Global properties):
- `XRAY_PROJECT_KEY` (default `SCRUM`)
- `JIRA_BASE_URL` = `https://<your-site>.atlassian.net`, to print links to the Test Execution
- `XRAY_BASE_URL`, only if your Xray uses a regional host

### 4. The repository
The jobs check the code out from GitHub: https://github.com/QMultiverse/GKES-lab (public, so no
credentials are needed).

### 5. The four jobs
For each row of the table: New Item → name → **Pipeline** → Pipeline section: **Pipeline script from SCM**,
Git, `https://github.com/QMultiverse/GKES-lab.git` (no credentials), branch `*/main`, **Script Path** as in the table.

In the same job's **General** section:
- **Do not allow concurrent builds**: ticked
- **Discard old builds**: ticked, Max # of builds to keep `30`
- **This project is parameterized**: add the parameters below

The parameters are configured here in Jenkins, not in the pipeline script: `lab-pipeline.groovy` never calls
`properties()`, which would overwrite them.

## Parameters

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `LAB_ENVIRONMENT` | Choice: `squad`, `SI` | the first choice | **Required.** Label for the run: passed to Robot as metadata `Environment` (shown in the report) and as `${LAB_ENVIRONMENT}`, and set as the Xray Test Environment. It must exist in Xray, or the publish fails |
| `TEST_PLAN` | String | `Regression` | Test Plan name: reused if one with this exact name exists, created if not. Use one per release or sprint, e.g. `Regression - Sprint 1` |
| `PUBLISH_TO_XRAY` | Boolean | ticked | Untick to run the tests without publishing |
| `STOP_DOCKER` | Boolean | ticked | Untick to keep the containers running between builds (faster) |

Only `LAB_ENVIRONMENT` must be defined: the build stops at once if it is missing. The others fall back to the
defaults above. A Choice parameter lists the default first; put the job's usual environment first. Use a
String parameter instead if you need free text.

The build's name shows the environment (e.g. `#3 squad`), and its description the Xray Test Execution.

## Linking a Robot test to a specific Xray test
Tests are matched to their Xray Test by a label the publisher adds (`rf-<suite file>-<test name>-<hash>`), so
renaming a Robot test creates a new Xray Test. To link a test to an existing Xray Test explicitly, tag it
with the key, e.g. `[Tags]    SCRUM-25`.
