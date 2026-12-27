# Observability: Prometheus, Pushgateway and Grafana

Live metrics from every part of the lab, four dashboards and five alert rules, all on this PC. Design and
reasoning: [docs/design/stage-2-observability.md](../docs/design/stage-2-observability.md).

```
 Windows                                    Docker network lab-observability
 gRPC server  127.0.0.1:9464 ◄──┐           ┌─ lab-kafka-consumer :9404   (Micrometer)
                                │           ├─ lab-kafka-exporter :9308   (certificate "metrics", Describe only)
 Jenkins / run.ps1              │           ├─ lab-es-exporter    :9114   (user lab-metrics, monitor only)
   python -m telemetry push ─┐  │           │
                             ▼  │ scrapes   │ every 5 s
          Pushgateway 127.0.0.1:9091 ◄── Prometheus 127.0.0.1:9090 (30 days) ◄── Grafana 127.0.0.1:3000
```

## Start it once, leave it running

```powershell
.\run.ps1 secrets                 # adds es_metrics_password and grafana_admin_password (keeps the others)
.\run.ps1 observability up        # checks the configuration, starts the three containers, prints the URLs
.\run.ps1 observability status    # each scrape target and whether it is up
.\run.ps1 observability check     # promtool on the Prometheus configuration; the dashboards against their source
.\run.ps1 observability down      # stops them; their data (volumes) stays
```

It is a Docker project of its own (`lab-observability`), like Jenkins, so it keeps collecting while builds start
and stop the lab stack. `restart: unless-stopped` brings it back after a reboot of Docker Desktop.

Grafana: http://127.0.0.1:3000, user `admin`, password `grafana_admin_password` from
`%USERPROFILE%\.lab\secrets.json`. **This lab sets it to `admin` by choice:** Grafana listens on 127.0.0.1 only,
so only this PC can reach it (any program or person using this PC could sign in). `.\run.ps1 secrets` creates a
random one; to change it, edit the secrets file and run
`docker exec lab-grafana grafana cli admin reset-admin-password <new password>`, because Grafana keeps its
password in its own database (the secrets file is used only when Grafana first creates it).

## What is collected

| Source | How | Examples |
|---|---|---|
| gRPC server | `prometheus_client` and a server interceptor (`grpc-service/server/grpc_metrics.py`), on 127.0.0.1:9464 (`GRPC_METRICS_PORT`, 0 = off) | `grpc_server_handled_total{grpc_method,grpc_code}`, `grpc_server_handling_seconds`, `lab_grpc_events_published_total{outcome}` |
| Java consumer | Micrometer (`ConsumerMetrics.java`), on port 9404 inside Docker (`METRICS_PORT`) | `lab_consumer_indexed_total`, `lab_consumer_dead_letters_total{reason}`, `lab_consumer_end_to_end_seconds`, `kafka_consumer_*`, `jvm_*` |
| Kafka | kafka-exporter, TLS with its own certificate `metrics` | `kafka_consumergroup_lag_sum`, `kafka_topic_partition_current_offset` |
| Elasticsearch | elasticsearch-exporter, HTTPS as `lab-metrics` | `elasticsearch_cluster_health_status`, `elasticsearch_indices_docs_primary` |
| Each build | `python -m telemetry push` (the pipeline; `.\run.ps1 telemetry <suite>` locally, as job `local`) | `lab_build_tests{status}`, `lab_test_duration_seconds`, `lab_wait_seconds{keyword,stat}` |

No metric carries message content, employee data or secrets as a label.

## Dashboards (folder "GKES lab")

| Dashboard | Shows |
|---|---|
| Service health (home) | targets up, Elasticsearch status; gRPC calls by method and status code, latency, calls in flight, events sent to Kafka; consumer throughput, bulk write time, JVM memory; documents and indexing rate |
| Pipeline flow | messages per topic, consumer lag (exporter's and consumer's view), delivery time Kafka → indexed, dead letters by reason, dead-letter topic size |
| Test trends | per Jenkins job: last build, tests by status, time per suite, delivery-time medians, slowest tests; link to the Robot report |
| ML Insights | stage 3 (`ml/`): each build's verdict, anomaly score and p-value, changes, predicted run time per Pabot setting, flaky rates, likely cause; pushed by Jenkins' ML insights stage (`python -m ml share --push`) |

The dashboards are code: `grafana/make_dashboards.py` writes `grafana/dashboards/*.json`. Change the script, run
it, commit both; `observability check` fails when they differ. Changes made in Grafana's UI are not kept.

## Alert rules

Shown in Grafana (Alerting → Alert rules); no contact point is set, so nothing leaves the PC.

| Alert | Fires when |
|---|---|
| Lab container stopped | the consumer or an exporter, up in the last 10 minutes, is down for 1 minute while the rest of the lab runs (quiet when the whole lab stops) |
| Dead letters rising | more than 10 dead letters in 5 minutes (a test run makes 4 on purpose) |
| Consumer falling behind | the group `kafka-es-consumer` more than 100 messages behind for 2 minutes |
| gRPC calls failing | more than 20% of calls fail for 2 minutes (NOT_FOUND left out: the tests ask for it) |
| Elasticsearch unhealthy | cluster status red for 1 minute |

## The build's snapshot

When the telemetry is built (Jenkins' evidence step, `.\run.ps1 telemetry <suite>`, `evidence-preview`), it asks
Prometheus what the services did during the run and keeps the answers in `telemetry.json` as
`build.service_metrics`: gRPC calls and errors, p95 latencies, records read and indexed, dead letters by reason,
the largest lag, Elasticsearch's status, targets never reached. Kept in the evidence for 180 days, after
Prometheus' 30 are gone; stage 3 uses them as features. When Prometheus is not running, `service_metrics` is null.

Counting short-lived services exactly:
- Prometheus records each counter's starting 0 at its creation time (`--enable-feature=created-timestamp-zero-ingestion`),
  and the consumer creates every series (each dead-letter reason, each topic) at 0 when it starts. So the first
  events of a fresh process are counted, not taken as the starting point.
- `run.ps1` waits (at most 7 s, only while Prometheus runs) for one last scrape before it stops the gRPC server: a
  1-second suite would otherwise often end between two scrapes.
- The counts are added up from the raw samples (a drop is a restart), because `increase()` extrapolates to the
  window's edges and would turn 7 calls of a 5-second server into 9.

## Security

- Every port is bound to 127.0.0.1; the lab's metrics endpoints are reachable inside Docker only (the gRPC
  server's on 127.0.0.1). Prometheus and Pushgateway have no login, which is why nothing is opened further.
- Scraping is plain HTTP on purpose: Jenkins makes a new CA for every build, which an always-on Prometheus could
  not keep trusting. The services' own connections stay mTLS.
- The exporters have their own least-privilege identities: certificate `metrics` (Kafka ACLs: Describe only on
  the lab topics and the consumer group) and user `lab-metrics` (Elasticsearch role `lab_metrics`: `monitor`).
- Grafana: no sign-up, no anonymous access, no usage reports or update checks.
