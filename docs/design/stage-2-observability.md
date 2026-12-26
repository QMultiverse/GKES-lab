# Stage 2 design: observability with Prometheus and Grafana

Status: **built** (revision 2: as built, with the recommended decisions of section 15; how to run it:
`observability/README.md`). Part of a three-stage plan:

1. **Build telemetry** (done): each build's results as data, in the evidence zip
   (`docs/design/stage-1-build-telemetry.md`).
2. **Observability** (this document): live metrics from every service, dashboards, alerts, and a summary of each
   run kept in the evidence.
3. **Machine learning**: anomaly detection, duplicate tests, and insights for stakeholders, trained on the data
   from stages 1 and 2.

## 1. Purpose

Today the lab answers one question per test: did it pass? Stage 1 added how long each test and each wait took.
It still cannot see **how the system behaved** while the tests ran:
- how many messages the consumer took in;
- why messages went to the dead-letter topic;
- how far behind Kafka the consumer fell;
- how quickly Elasticsearch accepted writes;
- how gRPC calls spread across methods and status codes.

Stage 2 adds that view:

- **Prometheus** collects metrics from the gRPC server, the Java consumer, Kafka and Elasticsearch every 5
  seconds.
- **Grafana** shows them in dashboards kept as code, with alert rules for live problems.
- **Pushgateway** receives each build's test telemetry, so test trends sit next to service behaviour.
- **At the end of every build**, a summary of what the services did during the run is written into
  `telemetry.json` (`build.service_metrics`). Prometheus keeps 30 days; the evidence keeps the history that
  stage 3 learns from.

**In scope:**
- metrics in the gRPC server and the Java consumer;
- two exporters (Kafka and Elasticsearch);
- the observability stack (Prometheus, Pushgateway, Grafana);
- four dashboards and the alert rules;
- the per-build snapshot and push;
- the new identities, and the `run.ps1` commands;
- tests and documentation.

**Not in scope:**
- machine learning, and the content of the ML Insights dashboard (stage 3);
- external alert notifications such as email or Slack;
- metrics from Jenkins itself (section 12).

## 2. Principles

| Principle | What it means here |
|---|---|
| Observe without changing behaviour | Metrics are counted alongside the existing code paths. No logic, timing or test changes |
| Never at the tests' expense | If Prometheus or Pushgateway is down, a build warns and carries on, and `service_metrics` stays null |
| Local and internal only | Every observability endpoint is reachable only from this PC (127.0.0.1) or inside Docker. Nothing is opened to the network |
| Least privilege | New read-only identities: a Kafka certificate that may only describe, an Elasticsearch user that may only monitor |
| No personal data, bounded labels | Labels are methods, status codes, topics, reasons, suites and Xray keys. Never employee data, message content or ids |
| Standard names | gRPC metrics follow the widely used `grpc_server_*` names. Lab metrics use the `lab_` prefix with Prometheus naming rules (`_total`, `_seconds`) |
| As code | The Prometheus configuration, alert rules, Grafana data sources and dashboards are files in the repo, loaded on start |

## 3. Architecture

```
 Windows (this PC)                              Docker
 ┌──────────────────────────┐                   ┌────────────────── lab stack (started per run) ──────────────────┐
 │ gRPC server  :50051 mTLS │                   │ kafka-consumer ── :9404/metrics (Docker network only)           │
 │   metrics → 127.0.0.1:9464◄────┐            │ kafka-exporter ── :9308 (certificate "metrics", describe only)  │
 │                          │     │            │ es-exporter    ── :9114 (user lab-metrics, monitor only)        │
 │ Jenkins agent / run.ps1  │     │            └──────────────────────────────┬──────────────────────────────────┘
 │   push   → 127.0.0.1:9091├──┐  │                                           │ network lab-observability
 │   snapshot ← 127.0.0.1:9090◄┐│  │            ┌────────────── observability stack (always on) ─────────────────┐
 └──────────────────────────┘ ││  └────────────┤ Prometheus  127.0.0.1:9090  scrapes every 5 s, keeps 30 days    │
                              │└──────────────►│ Pushgateway 127.0.0.1:9091  each build's test telemetry         │
                              └────────────────┤ Grafana     127.0.0.1:3000  dashboards, alert rules             │
                                               └────────────────────────────────────────────────────────────────┘
```

**Two Docker projects, as with Jenkins:**
- **The observability stack is always on.** It is a separate project in `observability/docker-compose.yml`, like
  `jenkins/`. Its data lives in named volumes, so it keeps 30 days of history through every lab start and stop,
  including the Jenkins builds that stop the lab afterwards.
- **The exporters belong to the lab stack**, in the main `docker-compose.yml`, profiles `kafka` and `all` (the
  Elasticsearch exporter also in `es`). They start and stop with the services they watch. When the lab is down,
  Prometheus shows their targets as down, which is a signal in itself.
- **A shared Docker network, `lab-observability`**, connects them. It is created once by `run.ps1` and outlives
  both projects, so stopping the lab never touches Prometheus' connection.
- **Reaching the gRPC server:** it runs on Windows, not in Docker, so Prometheus reaches it through
  `host.docker.internal`. A check on this PC showed that a container reaches a service listening only on
  127.0.0.1 this way, so the metrics endpoint stays localhost-only.

## 4. What is measured

### 4.1 gRPC server (`prometheus_client` and a server interceptor)

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `grpc_server_started_total` | counter | `grpc_service`, `grpc_method` | calls started |
| `grpc_server_handled_total` | counter | `grpc_service`, `grpc_method`, `grpc_code` | calls finished, by status code (OK, NOT_FOUND, …) |
| `grpc_server_handling_seconds` | histogram | `grpc_service`, `grpc_method` | how long calls took |
| `grpc_server_msg_sent_total` | counter | `grpc_service`, `grpc_method` | messages sent; for `StreamEmployees`, one per employee |
| `lab_grpc_in_flight_requests` | gauge | `grpc_service`, `grpc_method` | calls being handled at that moment (rises with parallel tests) |
| `lab_grpc_events_published_total` | counter | `event_type`, `outcome` (published, failed, disabled) | the employee events sent to Kafka |

- The interceptor wraps every method, so a new RPC is measured without code changes.
- The endpoint is `http://127.0.0.1:9464/metrics`. The port can be changed with `GRPC_METRICS_PORT`, and
  setting it to 0 turns metrics off. If the port is taken (a second server), the service runs without metrics.
- Python's own process metrics come with `prometheus_client` on Linux only, so the dashboard shows calls in
  flight rather than the process's memory.

### 4.2 Java consumer (Micrometer with its Prometheus registry)

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `lab_consumer_records_total` | counter | `topic` | messages read from Kafka |
| `lab_consumer_indexed_total` | counter | | documents Elasticsearch accepted |
| `lab_consumer_index_rejected_total` | counter | | documents Elasticsearch refused |
| `lab_consumer_dead_letters_total` | counter | `reason` (unsigned, bad-signature, expired, …) | messages sent to the dead-letter topic |
| `lab_consumer_skipped_total` | counter | | correctly signed messages that were not JSON, logged and skipped |
| `lab_consumer_bulk_seconds` | histogram | | time of each Elasticsearch bulk write |
| `lab_consumer_batch_retries_total` | counter | | batches retried after Elasticsearch or the dead-letter topic failed |
| `lab_consumer_end_to_end_seconds` | histogram | `topic` | from the message's Kafka timestamp to indexed: the pipeline's delivery time, as the consumer sees it |
| `kafka_consumer_*` | various | | Kafka client metrics through Micrometer's binder, including `records_lag_max` |
| `jvm_*` | various | | memory, garbage collection, threads |

- The endpoint is served by the JDK's built-in HTTP server, so there is no web framework. It is on port 9404
  inside Docker only (`METRICS_PORT`; 0, the default outside Docker, turns it off): no host port is published.
- `records_total` counts every message read, so a retried batch counts again; `indexed_total` counts once.
- The counts come from the places that already log them: "Indexed n of m", "Rejected …; sent to …",
  "Skipped …".

### 4.3 Kafka (kafka-exporter)

Topic offsets, messages per topic (including growth of `pipeline-dead-letter`), and **consumer group lag** for
`kafka-es-consumer`, seen from outside the consumer. If the consumer stops, its own metrics disappear, but this
lag keeps growing. The exporter connects with TLS and a new certificate, `metrics`, whose ACLs allow **Describe
only** on the lab topics and the consumer group.

### 4.4 Elasticsearch (elasticsearch-exporter)

Cluster health, document counts and indexing rate per index, and JVM memory. It connects over HTTPS, checks the
lab CA, and uses a new user, `lab-metrics`, with the `monitor` privilege only.

### 4.5 Each build's tests (pushed to Pushgateway)

After the telemetry step, the pipeline pushes a few gauges from `telemetry.json`. They are grouped by Jenkins job,
so each job keeps its latest build:

| Metric | Labels | From telemetry |
|---|---|---|
| `lab_build_info` | `build`, `commit`, `environment`, `test_plan`, `xray_test_execution` | which build (value 1) |
| `lab_build_tests` | `status` | passed, failed, skipped |
| `lab_build_duration_seconds` | `suite` | time per suite, and `all` |
| `lab_test_duration_seconds` | `suite`, `test`, `xray_key` | each test's duration, about 56 series |
| `lab_wait_seconds` | `keyword`, `stat` (min, median, max) | the pipeline's delivery times |
| `lab_build_last_push_timestamp_seconds` | | when it was pushed |

Prometheus scrapes these every 5 seconds, so each build appears as a step in the trend.

## 5. The run snapshot (the bridge to stage 1)

At the end of each build, just before the telemetry is written, a PromQL query covers the run's window (from
`build.started` to now). The answers go into `telemetry.json` as `build.service_metrics`:

```json
"service_metrics": {
  "window_s": 189,
  "grpc_calls": 412, "grpc_errors": 9, "grpc_p95_s": 0.004,
  "consumer_records": 236, "consumer_indexed": 220,
  "dead_letters": {"bad-signature": 2, "unsigned": 1, "expired": 1},
  "consumer_lag_max": 14, "bulk_p95_s": 0.031, "end_to_end_p95_s": 0.9,
  "es_status": "green", "targets_down": []
}
```

- **The history is in the evidence:** every build's service behaviour is kept for 180 days in its zip, with a
  SHA-256, even though Prometheus keeps only 30 days.
- **These become stage 3's features:** the anomaly model can see "dead letters doubled" or "lag 4 times the
  usual", not only test times.
- **If Prometheus can't be reached,** `service_metrics` is null and the build log notes it. This is not a
  warning, because the observability stack is optional.
- **As built:** `grpc_errors` counts every call not OK, NOT_FOUND included (the tests cause it on purpose, so a
  steady number is normal; the alert leaves it out). `targets_down` lists the lab targets Prometheus knew but
  never reached during the run, not those stopped at the end (each run stops the gRPC server on purpose). A
  value is null when no service reported it: a gRPC-only run has no consumer figures. The window is at least
  60 s.
- **Exact counts (found in the local end-to-end run):** the gRPC suite takes about a second, so Prometheus often
  saw the server once or not at all, and series created by their first event (a dead letter's reason) had that
  first count taken as the starting point: the first run showed no gRPC calls and 1 dead letter instead of 4.
  Fixed three ways: Prometheus records each counter's creation-time 0 (`created-timestamp-zero-ingestion`), the
  consumer creates its series at 0 when it starts, and `run.ps1` waits (up to 7 s, only while Prometheus runs)
  for a last scrape before stopping the gRPC server. The snapshot then adds up the raw samples itself instead of
  using `increase()`, whose extrapolation turned 7 calls into 9.
- The telemetry contract gains checks for this object: known keys, numbers zero or more, a dictionary of reasons.
  The schema stays at version 1, because the field was reserved as "object or null".

## 6. Dashboards (Grafana, provisioned from `observability/grafana/`)

| Dashboard | Panels |
|---|---|
| **Service health** | Targets up; gRPC calls per second by method, error ratio, p50 and p95 latency; consumer throughput; Elasticsearch bulk latency; cluster health; JVM and process memory |
| **Pipeline flow** | Messages per topic; consumer lag, both the consumer's view and the exporter's; end-to-end delivery p95; dead letters by reason; index rejections |
| **Test trends** | Builds by result; duration per suite over builds; slowest tests; wait medians per keyword over builds; the current build's identity |
| **ML Insights** | Prepared with empty panels for anomaly score, flagged tests and duplicate candidates. Filled in stage 3 |

- **Each dashboard links to the others** and to Jenkins.
- **The Test trends dashboard links each build to its Robot report** in Jenkins.
- **Dashboards are read-only in the UI:** a change is made in the JSON file and reviewed in git.

## 7. Alert rules (Grafana alerting, provisioned)

| Alert | Condition | Why |
|---|---|---|
| Target down ("Lab container stopped") | the consumer or an exporter, up in the last 10 minutes, down for 1 minute while the rest of the lab is up. The gRPC server is left out: each run starts and stops it | a service or exporter stopped |
| Dead letters rising | more than 10 dead letters in 5 minutes (a test run makes 4 on purpose, so a run alone never fires it) | messages are being refused |
| Consumer falling behind | group lag above 100 for 2 minutes | the pipeline is not keeping up |
| gRPC errors | more than 20% of calls failing for 2 minutes, NOT_FOUND excluded because tests cause it on purpose | the service is failing |
| Elasticsearch unhealthy | cluster status red for 1 minute | writes will fail |

Alerts show in Grafana's alert list and on the dashboards. **No notifications leave the PC.** A contact point,
such as email or Slack, is a later choice for you to make.

## 8. Security and identities

| Item | Change |
|---|---|
| **Certificate `metrics`** (client) | added to `security/make_certs.py`, so Jenkins makes it fresh per build like the others |
| **Kafka ACLs** for `User:metrics` | Describe on the 5 lab topics and the group `kafka-es-consumer`. Nothing else |
| **Elasticsearch user `lab-metrics`** | role `lab_metrics`: cluster `monitor`, indices `monitor` on `kafka-messages-*` and `test-employee-index*`. Created by es-init, only when the secrets file has `es_metrics_password` (an older file, such as Jenkins' before it is updated, still works: the exporter is then refused) |
| **Lab secrets file: 2 new keys** | `es_metrics_password` and `grafana_admin_password`. `.\run.ps1 secrets` adds missing keys and keeps the existing ones |
| **Grafana** | admin password from the secrets file; anonymous access and sign-up off |
| **Prometheus and Pushgateway** | no login (they have none of their own), so 127.0.0.1 only, like Jenkins. Pushgateway accepts pushes from this PC only |
| **Scrape traffic** | plain HTTP, but only inside Docker or on 127.0.0.1. Metrics hold no secrets or personal data |

**Why scraping is not mTLS:** Jenkins makes a new CA for every build, while the observability stack is always
on. With mTLS, Prometheus would trust one CA but meet a different one on every Jenkins build. Keeping the
endpoints unreachable from the network gives the same protection without that problem. The services' own
connections stay mTLS, as now.

## 9. Pipeline and command changes

**Jenkins (`jenkins/lab-pipeline.groovy`), in Publish evidence:**
1. **Build telemetry, with the snapshot:** `python -m telemetry build` asks Prometheus for the run window itself
   (no separate step) and fills in `service_metrics`. If Prometheus can't be reached, a note in the log.
2. **Push:** `python -m telemetry push --suite all` sends the build's gauges to Pushgateway, when the telemetry
   was written. If that fails, a warning.
3. **Evidence upload:** unchanged. All three run only when `EVIDENCE_BUCKET` is set, as before.

**`run.ps1`:**

| Command | What it does |
|---|---|
| `observability up` | creates the `lab-observability` network if needed, then starts Prometheus, Pushgateway and Grafana, and prints the URLs |
| `observability down` | stops them and keeps their data |
| `observability status` | the scrape targets and whether each is up, from Prometheus' API |
| `observability check` | validates the Prometheus configuration and rules with `promtool`, and the dashboard files |

- **`grpc-server` and `services`** start the gRPC server with its metrics endpoint.
- **Local runs push as job `local`,** and only from `.\run.ps1 telemetry <suite>` while Pushgateway runs, so
  local experiments never mix with Jenkins' trends (the Test trends dashboard picks the job).

## 10. Changes

| File | Change |
|---|---|
| `observability/` (new) | `docker-compose.yml`; `prometheus/prometheus.yml` and `rules.yml`; `grafana/provisioning/` (data source, dashboards, alert rules); `grafana/dashboards/*.json` |
| `grpc-service/server/grpc_metrics.py` (new) | the interceptor and the metrics endpoint; `employee_server.py` and `kafka_publisher.py` gain a few lines. Tests: `grpc-service/tests/` |
| `kafka-pipeline/consumer-java` | `pom.xml`: Micrometer and its Prometheus registry. New `ConsumerMetrics.java` (registry and endpoint). `KafkaToElasticsearch.java` counts and times what it already logs; `Settings.java` gains `METRICS_PORT` |
| `observability/grafana/make_dashboards.py` (new) | writes the dashboard JSON from readable definitions; `--check` compares |
| `docker-compose.yml` | kafka-exporter, es-exporter, the `lab-observability` network, the `metrics` ACLs in kafka-init, the `lab-metrics` user in es-init |
| `security/make_certs.py`, `security/lab_secrets.py` | the `metrics` certificate; the two new secrets |
| `telemetry/` | `snapshot.py` (PromQL), `push.py`, and the contract for `service_metrics` |
| `jenkins/lab-pipeline.groovy`, `run.ps1` | sections 9 and 10 |
| `requirements.txt` | `prometheus_client` |
| READMEs, technical guide | a new "Observability" chapter |

## 11. Tests and checks

**Unit tests:**
- **gRPC:** the interceptor counts each call with its status code (OK, and NOT_FOUND from an unknown id), times it,
  and counts stream messages. The publisher counts published, failed and disabled.
- **Java (JUnit):** dead letters counted by reason; indexed, rejected and skipped counts; the bulk timer; the
  endpoint serves Prometheus' text format.
- **Telemetry:** the snapshot's PromQL answers turned into `service_metrics`, with Prometheus stubbed; a null
  result when it can't be reached; the contract rules for `service_metrics`; the push payload.
- **Configuration:** `promtool check config` and `check rules`; every dashboard file loads, has a unique id, and
  uses the provisioned data source.

**Local:** `observability up`, then a full `.\run.ps1 test all`. Then check:
- every target up in `observability status`;
- the four dashboards showing data;
- `telemetry.json` holding `service_metrics`;
- an alert firing when the consumer is stopped by hand.

**Jenkins:** one `lab-all` build with the observability stack up. The log shows the snapshot and the push,
Grafana's Test trends dashboard shows build 21, and the evidence zip's telemetry carries `service_metrics`.

**The existing tests are unchanged:** all 56 Robot tests, 44 Java tests and 104 Python tests must still pass.

## 12. Choices made, and the alternatives

| Choice | Chosen | Alternative, and why not |
|---|---|---|
| Where the stack runs | its own always-on project, like Jenkins | a profile of the lab stack: Jenkins builds stop the lab, so Prometheus would stop and miss the history between builds |
| Scrape security | localhost or Docker-internal, plain HTTP | mTLS: Jenkins' per-build CA cannot match an always-on Prometheus (section 8) |
| Kafka lag | both the consumer's own metrics and kafka-exporter | the consumer only: its lag disappears exactly when the consumer fails |
| Jenkins metrics | left out | the Prometheus plugin: adds queue and executor data, but needs a plugin and permissions, and build data already comes from telemetry |
| Notifications | none outside the PC | email or Slack: sends data outside the lab, so it is your later choice |
| Metrics library for Java | Micrometer | the Prometheus Java client: Micrometer also brings the Kafka client binder ready-made |

## 13. Cost and resources

- **No cloud cost:** everything runs on this PC.
- **Memory:** about 0.6 GB more while the observability stack and exporters run. Prometheus is about 200–300 MB,
  Grafana about 150 MB, and Pushgateway and the two exporters about 20 MB each.
- **Disk:** Prometheus' 30 days at a 5-second interval is a few hundred MB at most, in a named volume.

## 14. Your steps

1. **Approve the downloads,** each pinned to its latest stable version when built:
   - Docker images: Prometheus, Pushgateway, Grafana OSS, kafka-exporter, elasticsearch-exporter;
   - the Python package `prometheus_client`;
   - the Maven packages Micrometer core and its Prometheus registry.
2. **Update the Jenkins credential `lab-secrets`** with your secrets file after `.\run.ps1 secrets` adds the two
   new keys. Jenkins' lab stack needs `es_metrics_password` for the Elasticsearch exporter. This is the only
   Jenkins change.
3. **Start the observability stack** with `.\run.ps1 observability up` before the Jenkins test build, and leave
   it running.
4. **No AWS change.**

## 15. Decisions for you

1. **Always-on observability stack,** like Jenkins (recommended), or started and stopped with the lab?
2. **Scrape security:** localhost or Docker-internal plain HTTP (recommended, section 8), or mTLS with a fixed
   CA for observability (about half a day more, and more to maintain)?
3. **Jenkins metrics:** leave out (recommended), or add the Prometheus plugin?
4. **Alerts:** shown in Grafana only (recommended), or prepare a contact point?
5. **Prometheus retention:** 30 days (recommended)?

## 16. Effort and order

About **2 days**:

| Step | Work |
|---|---|
| 1 | Observability stack, network, `run.ps1` commands, `promtool` check: half a day |
| 2 | gRPC metrics and the Java consumer's metrics, with unit tests: half a day |
| 3 | Exporters, the `metrics` identity, ACLs and the Elasticsearch user: a quarter of a day |
| 4 | Snapshot, push, contract and pipeline steps, with unit tests: a quarter of a day |
| 5 | The four dashboards and the alert rules: half a day |
| 6 | Local end-to-end check, a Jenkins build with you, and documentation: the rest |

## 17. How stage 3 uses this

- **Features for the anomaly model:** `service_metrics` in every build's telemetry, in the evidence: dead letters
  by reason, lag, latency p95s, throughput.
- **The ML Insights dashboard** is already provisioned. Stage 3 pushes its scores through Pushgateway and the
  panels fill in.
- **Alerts and anomalies complement each other:** alert rules catch known problems against fixed thresholds;
  the stage 3 model catches unusual combinations that no threshold describes.
