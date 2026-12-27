# Jenkins pipelines → Xray

One pipeline per suite, plus one that runs them all in turn. Each runs its Robot suites and publishes the results
to Xray (Jira project `SCRUM`):

| Job (suggested name) | Script path | Suites | Xray Test Set(s) | Docker |
|---|---|---|---|---|
| `lab-grpc` | `jenkins/Jenkinsfile.grpc` | grpc | gRPC service | no |
| `lab-kafka` | `jenkins/Jenkinsfile.kafka` | kafka | Kafka pipeline | yes |
| `lab-es` | `jenkins/Jenkinsfile.es` | es | Elasticsearch | yes |
| `lab-e2e` | `jenkins/Jenkinsfile.e2e` | e2e | End to end | yes |
| `lab-all` | `jenkins/Jenkinsfile.all` | grpc, kafka, es, e2e | all four | yes |
| `lab-healthcheck` | `jenkins/Jenkinsfile.healthcheck` | the `healthcheck` tests of grpc, es, kafka | none (not published) | yes |
| `lab-mutation` | `jenkins/Jenkinsfile.mutation` | all four, once per mutant (stage 3) | none (not published) | yes |
| `lab-chaos` | `jenkins/Jenkinsfile.chaos` | all four, with one fault switched on (stage 3) | none (not published) | yes |
| `lab-ml-train` | `jenkins/Jenkinsfile.ml-train` | none: scores the ML models on the history in S3 (stage 3) | none | no |

Every build: **Setup → Build: consumer (kafka and e2e jobs) → Health status → Test: \<suite\> → Robot report →
Publish to Xray → Cleanup** (`jenkins/lab-pipeline.groovy`, shared by all the jobs). `lab-all` adds **Start
services** before the tests, and runs its four Test stages side by side inside **Tests**. See [Health check](#health-check) for how
unhealthy services skip tests. *Build: consumer* runs the JUnit tests of the Java consumer and of the Java Kafka
client the Kafka keywords use, with Maven (on the agent's PATH), shows them under *Test Result*, and packages
the jar the client runs from; the Kafka suite then builds the consumer's Docker image. *Setup* also
makes fresh lab certificates (`certs\`, used for the gRPC service's mutual TLS) in every build, so no certificate
is kept between builds or stored in Jenkins.

`lab-all` starts everything once (*Start services*: Docker, and one gRPC server in the background), then runs
the four suites **at the same time**, as parallel stages *Test: grpc*, *Test: kafka*, *Test: es* and *Test: e2e*,
so the stage view still shows which suite failed. Failed tests turn that suite's stage and the build UNSTABLE;
the other suites carry on. The results are merged (`.\run.ps1 combine`) into one Robot report and published in
**one upload** as **one Test Execution** with all the tests, each still in its own suite's Test Set. A suite that
produced no results at all fails the build after the rest is published. The build description shows each
suite's result (e.g. `gRPC service 18/18, Kafka pipeline 21/21, ...`) and the Test Execution.

Within a suite, `PARALLEL_TESTS` sets how many tests run at the same time (Pabot; see [Parameters](#parameters)).
The tests are written to be independent of each other; the end-to-end tests are the exception (E2E002 and E2E003
work on the employee E2E001 creates), so they always run in order.

In Xray, each build:
- creates or updates the suite's tests as automated tests of type **Robot** (unstructured): the definition is
  the Robot test (file, suite, name and its keywords), updated only when the test changes
- adds them to the suite's **Test Set** (created on first use)
- creates a **Test Execution** inside the **Test Plan** named by the `TEST_PLAN` parameter (default
  `Regression`: reused if it exists, created if not), with the `LAB_ENVIRONMENT` as its Test Environment
- gives each test run its status, a comment listing every keyword with PASS/FAIL (and the failure message), and
  a Robot **log.html of just that test** as evidence, all in the one results upload
- attaches the run's full **report.html, log.html and output.xml** to the Test Execution

Failed tests make the build **UNSTABLE** and are still published. Only Jenkins publishes: on a developer
machine `xray_publisher publish` refuses to upload; use `.\run.ps1 xray-preview <suite>` (or `all`, after `.\run.ps1 combine`) to see what would be sent.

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

### 3. Xray and Jira credentials
Manage Jenkins → Credentials → System → Global → **Add credentials**, twice, both **Username with password**:

| ID | Username | Password | Used for |
|---|---|---|---|
| **`xray-cloud-api`** | the Xray API key's **Client ID** | its **Client Secret** | tests, Test Sets, Test Plans, results, evidence |
| **`jira-api`** | your Jira login email | a Jira **API token** (id.atlassian.com → Security → API tokens) | attaching the Robot reports to the Test Execution: the Xray key cannot attach files to Jira issues |

Global environment variables (Manage Jenkins → System → Global properties → Environment variables):
- **`JIRA_BASE_URL`** = `https://<your-site>.atlassian.net`: **required**, the Jira site to attach the reports
  to (Xray's answers do not name it). The publish also prints the link to the Test Execution with it.
- `XRAY_PROJECT_KEY` (default `SCRUM`)
- `XRAY_BASE_URL`, only if your Xray uses a regional host

Both credentials and `JIRA_BASE_URL` are required: the publish stops before sending anything if one is missing.

### 3b. The lab passwords

Elasticsearch and Kibana need passwords, and Kafka messages are signed with a secret (see
`elasticsearch-tests/README.md` and `kafka-pipeline/README.md`). They come from the lab secrets file:

1. On this PC, once: `.\run.ps1 secrets`. It makes `%USERPROFILE%\.lab\secrets.json` with random passwords
   (nothing is printed).
2. Manage Jenkins → Credentials → System → Global → **Add credentials** → Kind **Secret file**, ID
   **`lab-secrets`**, File: that `secrets.json`.

Every job, the health check included, needs it: a build without it stops at once with "lab-secrets" not found.
Use the same file as your local runs: Jenkins and local runs share the Docker containers on this PC. To change
the passwords, edit or delete the file, run `.\run.ps1 secrets`, and upload it again. When a later step adds
a value (as the Kafka step added `kibana_password` and `kafka_hmac_key`), `.\run.ps1 secrets` adds it to the
file, keeping the others, and the file must be uploaded again (Credentials → `lab-secrets` → Update), or
builds stop with "... is missing from ...: run .\run.ps1 secrets to add it".

Observability added two values, `es_metrics_password` and `grafana_admin_password`. They are optional: with an
older file the builds still run, but es-init does not create the user `lab-metrics`, so Prometheus gets no
Elasticsearch figures from Jenkins' builds. Upload the file again once `.\run.ps1 secrets` has added them.

### Xray project setup
- A test type named **`Robot`** of kind **Unstructured** (Xray project settings → Test Types)
- The Test Environments used by `LAB_ENVIRONMENT` (`squad`, `SI`). Xray's results import does not create them;
  they were registered once through the Xray API on a Test Execution kept for that purpose (SCRUM-37)

### 3c. The S3 evidence bucket
Builds upload their evidence (results, Xray keys, the build's telemetry, a manifest with every file's SHA-256),
as one zip per build, to an S3 bucket, set up once by hand: [infra/README.md](../infra/README.md). Jenkins needs the credential **`aws-evidence`** (Username
with password: the access key id and secret of the `lab-jenkins-evidence` user) and, under Manage Jenkins →
System → Global properties → Environment variables, **`EVIDENCE_BUCKET`** and **`EVIDENCE_REGION`**. Without
`EVIDENCE_BUCKET` the builds skip the upload.

### 3d. Observability (optional)
Prometheus, Pushgateway and Grafana run on this PC next to Jenkins, always on: `.\run.ps1 observability up`, once
([observability/README.md](../observability/README.md)). Nothing to set in Jenkins. While they run:
- Prometheus collects the metrics of each build's lab stack (gRPC server, consumer, Kafka and Elasticsearch
  exporters) every 5 s;
- the telemetry step asks Prometheus what the services did during the run and keeps it in `telemetry.json`
  (`service_metrics`, in the evidence zip);
- after the telemetry, `python -m telemetry push` sends the build's figures to Pushgateway, for Grafana's Test
  trends dashboard (grouped by job). Both happen in the evidence step, so only when `EVIDENCE_BUCKET` is set.

When the observability stack is down, a build logs "service_metrics is null" and "WARNING: telemetry not pushed"
and carries on: its result never depends on observability.

### 3e. ML insights (stage 3)
After **Publish evidence**, the **ML insights** stage brings the job's dataset (below `ml/` in the evidence
bucket) up to date with the builds uploaded since, scores this build, keeps the insights in S3, archives
`results/<suite>/ml-insights.json` and adds a headline to the build description, e.g. "ML: collecting: 3 of 5
comparable builds" or "ML: unusual: Kafka to indexed p95 22.3x its median …" ([ml/README.md](../ml/README.md)).
It also archives `ml-insights.html` (the same, as a page; Jenkins' default security policy shows it without its
styling), pushes the figures to Grafana's **ML Insights** dashboard (a warning if the observability stack is down)
and, when the build published to Xray, adds an **ML insights** comment to its Test Execution (the `jira-api`
credential; a warning if that fails). lab-chaos builds are judged against lab-all's (`ML_BASELINE_JOB`) and never
go to Xray.
It needs the evidence upload, and the `aws-evidence` key needs the `ml/` rights: update the stack once with the
current `infra/evidence-bucket.yaml` ([infra/README.md](../infra/README.md#looking-after-it)). Until then the
stage logs "WARNING: no ML insights" (AccessDenied) and the build carries on: ML is advisory and never changes a
build's result.

For build health to switch on, builds must be comparable: the same `PARALLEL_TESTS` (4 by default), no fault or
mutant switched on. A schedule (**Build periodically**, e.g. `H */2 * * *` on lab-all) gathers them quickly.

### 4. The repository
The jobs check the code out from GitHub: https://github.com/QMultiverse/GKES-lab (public, so no
credentials are needed).

### 5. Copy Artifact plugin
Manage Jenkins → Plugins → Available plugins → **Copy Artifact** → Install. The suite jobs use it to read the last
`lab-healthcheck` result.

### 6. The jobs
Create `lab-grpc` first; for the others, New Item → name → **Copy from** `lab-grpc` and change only the
**Script Path**: the parameters and settings come along. For each row of the table: New Item → name → **Pipeline** → Pipeline section: **Pipeline script from SCM**,
Git, `https://github.com/QMultiverse/GKES-lab.git` (no credentials), branch `*/main`, **Script Path** as in the table.

In the same job's **General** section:
- **Do not allow concurrent builds**: ticked
- **Discard old builds**: ticked, Max # of builds to keep `30`
- **This project is parameterized**: add the parameters below

The parameters are configured here in Jenkins, not in the pipeline script: `lab-pipeline.groovy` never calls
`properties()`, which would overwrite them.

`lab-healthcheck` (copy of `lab-grpc`, Script Path `jenkins/Jenkinsfile.healthcheck`) also needs:
- **Build Triggers → Build periodically**: `H/60 * * * *` (hourly)
- **Permission to Copy Artifact**: ticked, projects `lab-*`, so the suite jobs may read its result
- Parameter **`STOP_DOCKER` unticked**, so the stack stays up between runs (the suite jobs' Cleanup still stops
  it; the next health check starts it again). `LAB_ENVIRONMENT`, `TEST_PLAN` and `PUBLISH_TO_XRAY` are not used.
- Choice parameter **`SIMULATE_UNHEALTHY`**, choices `none` (first, so it is the default), `grpc`, `es`, `kafka`:
  see [Testing with a simulated outage](#testing-with-a-simulated-outage).

`lab-mutation` (copy of `lab-grpc`, Script Path `jenkins/Jenkinsfile.mutation`; stage 3,
[ml/README.md](../ml/README.md#mutants-phase-3d)) runs every suite once with no mutant, then once per deliberate
bug in `mutation/mutants.json`, about an hour, and archives the kill matrix (`results/mutation/kill-matrix.json`;
also kept in S3 below `ml/mutation/` when `EVIDENCE_BUCKET` is set). It never publishes to Xray. Its parameters
replace the copied ones:
- String **`MUTANTS`**, default `all` (or mutant ids separated by commas)
- Choice **`PARALLEL_TESTS`**: `4` first, so the runs match lab-all's
- Boolean **`STOP_DOCKER`**, ticked
- Delete whichever of `LAB_ENVIRONMENT`, `TEST_PLAN`, `PUBLISH_TO_XRAY` and `UPLOAD_EVIDENCE` came with the copy:
  not used
- Build Triggers: none (run it on demand, e.g. after a change to the tests). The agent has one executor, so it
  waits for a running lab-all build rather than sharing Docker with it.

`lab-chaos` (copy of `lab-all`, Script Path `jenkins/Jenkinsfile.chaos`; stage 3, the chaos benchmark,
[ml/README.md](../ml/README.md#the-chaos-benchmark-phase-3c)) runs all four suites like lab-all with one fault
switched on, so ML can be scored on builds whose cause is known. It never publishes to Xray; its evidence goes
to S3 and its ML insights judge it against lab-all's normal builds. Add one parameter to the copied ones:
- Choice **`FAULT`**, the 14 faults, one per line: `consumer-slow:200`, `consumer-slow:1000`, `grpc-slow:50`, `grpc-slow:300`, `es-pause:10`, `es-pause:30`, `es-starved:0.5`, `es-starved:0.25`, `kafka-pause:5`, `kafka-pause:15`, `dead-letter-flood:50`, `dead-letter-flood:500`, `host-memory:4`, `host-memory:8`
- Keep `PARALLEL_TESTS` at `4` (lab-all's). ML needs the evidence: it is uploaded whenever `EVIDENCE_BUCKET` is
  set, so leave `UPLOAD_EVIDENCE` ticked if the job has it (without the parameter the upload happens);
  `PUBLISH_TO_XRAY` is ignored
- No trigger: run it with **Build with Parameters**, each fault twice (28 builds, about 4 hours), when lab-all is
  idle. `host-memory` never leaves the PC with less than 1.5 GB free.

`lab-ml-train` (Script Path `jenkins/Jenkinsfile.ml-train`; no parameters needed) scores every ML model on the
history in S3: lab-all's normal builds, lab-chaos's labelled builds and lab-mutation's latest kill matrix. It
archives `results/ml/evaluation.md` (the results document), `evaluation.json` and `review-list.csv` (what ML asks
a person to decide, as `ml/reviews.csv` rows with the decision empty), and keeps the scores and the model cards
below `ml/` in the bucket. No Docker, no tests, nothing to Xray; about a minute. Trigger: **Build periodically**
`H 6 * * 1` (weekly), and **Build after other projects are built**: `lab-chaos, lab-mutation`. Optional global
variables: `ML_CHAOS_JOB`, `ML_BASELINE_JOB`, `ML_MUTATION_JOB` when the jobs have other names.

## Parameters

| Parameter | Type | Default | Meaning |
|---|---|---|---|
| `LAB_ENVIRONMENT` | Choice: `squad`, `SI` | the first choice | **Required.** Label for the run: passed to Robot as metadata `Environment` (shown in the report) and as `${LAB_ENVIRONMENT}`, and set as the Xray Test Environment. It must exist in Xray, or the publish fails |
| `TEST_PLAN` | String | `Regression` | Test Plan name: reused if one with this exact name exists, created if not. Use one per release or sprint, e.g. `Regression - Sprint 1` |
| `PUBLISH_TO_XRAY` | Boolean | ticked | Untick to run the tests without publishing |
| `STOP_DOCKER` | Boolean | ticked | Untick to keep the containers running between builds (faster) |
| `PARALLEL_TESTS` | Choice: `1`, `2`, `4`, `8` | `1` | How many tests of a suite run at the same time (Pabot). In `lab-all` each of the four suites gets this many, so `4` means up to 16 Robot processes. The end-to-end tests always run in order |
| `UPLOAD_EVIDENCE` | Boolean | ticked | Optional: untick to skip uploading the build's evidence to S3 ([infra/README.md](../infra/README.md)). Without the parameter the evidence is uploaded |

Only `LAB_ENVIRONMENT` must be defined: the build stops at once if it is missing. The others fall back to the
defaults above. A Choice parameter lists the default first; put the job's usual environment first. Use a
String parameter instead if you need free text.

The build's name shows the environment (e.g. `#3 squad`), and its description each suite's result, the Xray
Test Execution and the build's evidence folder in S3.

On these suites parallel running saves little: the tests are short, and each Pabot process has to start Robot
and connect first. It pays off as suites grow or wait longer. Publishing is where builds used to spend most of
their time (one evidence call per test): it is now one upload per build.

## Health check
Every Robot test is tagged, in its own `[Tags]`, with the services it uses, and each service has one test
tagged `healthcheck` (the suites' TC001):

| Tests | Service tags | Health check test |
|---|---|---|
| gRPC TC001–TC020 | `grpc` | TC001: Verify GRPC Server Connection |
| Elasticsearch TC001–TC016 | `es` | TC001: Verify Elasticsearch Connection |
| Kafka TC001, TC002 and TC016–TC021 (connection, topic, TLS and permissions) | `kafka` | TC001: Verify Kafka Connection |
| Kafka TC004–TC014 and TC022–TC025 (verified in Elasticsearch) | `kafka` `es` | |
| End to end E2E001–E2E003 | `grpc` `kafka` `es` | (none: depends on the three above) |

A test is skipped when any of its services is unhealthy. So with Elasticsearch down, the Kafka-only tests still
run: the Kafka suite setup connects to Elasticsearch only when `es` is not skipped, and `run.ps1` starts Kafka
alone (not Elasticsearch and the Java consumer). Tag new tests the same way.

- **`lab-healthcheck`** runs hourly: `.\run.ps1 health` runs the `healthcheck` tests, each service
  on its own (Kafka's without Elasticsearch), and writes
  `results/healthcheck.json` (time, and per service PASS or FAIL), which the job archives. Its build is red when
  a service is unhealthy; its description lists each service's status. Nothing is published to Xray: the same
  TC001 tests are published by the suite jobs.
- **The suite jobs**, in the *Health status* stage, read the last completed `lab-healthcheck` build's
  `healthcheck.json` (Copy Artifact). For every unhealthy service they pass `--skip <service>` to Robot, which
  marks the tests tagged with it **SKIP** without running them; `run.ps1` starts only what the remaining tests
  need (nothing, for a fully skipped suite). The stage and the build turn **yellow (UNSTABLE)** with e.g.
  "13 kafka tests skipped: es failed the health check (lab-healthcheck, 4 min ago)".
- **No result, or one older than `HEALTHCHECK_MAX_AGE_MINUTES`** (default 70, to suit the hourly schedule; set it as a job parameter or a
  global variable to change it): nothing is skipped, every test runs.
- **Xray**: skipped tests are left out of the import; a suite whose tests were all skipped publishes nothing,
  and the build description says "skipped, nothing published".
- Locally: `.\run.ps1 health`, or skip services by hand, e.g. `.\run.ps1 test kafka --skip es`.

### Testing with a simulated outage
Run `lab-healthcheck` with **Build with Parameters → `SIMULATE_UNHEALTHY` = `grpc`** (or `es`, `kafka`): that
service's TC001 fails with "Simulated grpc outage", the build is red and named "simulated grpc outage", and
`healthcheck.json` records it. Then run a suite job within 70 minutes: its Health status stage reports the
simulated outage and the tests tagged with that service are skipped. It only affects `lab-healthcheck`: the suite
jobs' own TC001 never fails because of it. The next scheduled run uses the default `none`, which ends the
outage. Locally: `$env:SIMULATE_UNHEALTHY = "grpc"; .\run.ps1 health`.
- `run.ps1`'s suites table lists the services every test of a suite is tagged with; keep it in step with the
  tests' tags.

## Robot tests and their Xray keys
Each Robot test carries its Xray key as a tag, so the link is visible in the `.robot` file and the report:

```robotframework
TC001: Verify GRPC Server Connection
    [Tags]    SCRUM-20    smoke    connection
```

- A test with a key tag is published to that Xray Test, even after it is renamed. A key tag that is not an
  Xray Test in the project fails the publish.
- A new test without one is still published: the publisher finds or creates its Xray Test by a label it adds
  (`rf-<suite file>-<test name>-<hash>`), and the Publish log and the build description list it with its key.
  Add the tag by hand, or locally with `.\run.ps1 xray-tags <suite>` (reads Xray only, edits the suite's
  `.robot` file), then review with `git diff` and commit. Until it has a tag, renaming the test creates a
  new Xray Test.
- The key tag is not copied into the Xray Test's labels; the other Robot tags are.

### Tagging a new suite or new tests
**Run, then tag** (the usual way, only Jenkins writes to Xray):
1. Run the suite's job: its first build creates the Xray tests and publishes the results; the description
   says how many tests have no key tag.
2. Locally: `.\run.ps1 xray-tags <suite>`, review with `git diff`, commit and push.

**Create, then run** (`.\run.ps1 xray-create <suite>`), for tests that should be in Xray before they first run:
- Reads the suite with a Robot **dry run** (nothing is executed, no Docker needed), so the definitions are the
  same as a real run's, then shows what it would do and asks you to type `yes`.
- Creates the missing Robot tests (definitions only, never results), adds them to the suite's Test Set and
  writes their key tags into the `.robot` file. Tests already in Xray are only tagged. Review with `git diff`,
  commit and push.
- It is the one local command that writes to Xray, using the API key in `~/.xray/credentials.json`.
