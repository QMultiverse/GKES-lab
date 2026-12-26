# Kafka → Java consumer → Elasticsearch pipeline

Robot Framework tests for a streaming pipeline: JSON messages produced to Kafka are consumed by a Java
service, enriched, and indexed in Elasticsearch. For the shortest path to a green run, see [QUICK_START.md](QUICK_START.md).

```
Producer (tests / gRPC service) ──▶ Kafka topics ──▶ Java consumer (enrich) ──▶ Elasticsearch  kafka-messages-<topic>-<date>
```

The services run from the lab's shared **root `docker-compose.yml`**. This folder holds the Java consumer,
the Robot libraries and keywords, and the tests.

```
kafka-pipeline/
├── consumer-java/                               Java consumer: Kafka -> Elasticsearch (Maven project, Dockerfile),
│                                                and the Java Kafka client the tests send and read messages with
├── libraries/KafkaLibrary.py                    produce, consume, topics (messages through the Java client)
├── libraries/java_kafka_client.py               runs the Java Kafka client for KafkaLibrary.py
├── libraries/ElasticsearchVerificationLibrary.py  find and check the indexed messages
├── keywords/kafka_es.robot                      reusable keywords
└── tests/kafka_es_pipeline_tests.robot          21 test cases (10 of them security tests)
```

## Running

From the repository root (Windows, Docker Desktop, Python 3.13):

```powershell
.\run.ps1 setup                          # once: .venv, requirements
.\run.ps1 test kafka                     # starts the "kafka" Docker group if needed, then runs the suite
.\run.ps1 test kafka --include smoke     # any robot options after the suite name
```

The report is written to `results\kafka\report.html`. In Jenkins this suite is the `jenkins/Jenkinsfile.kafka`
pipeline, which also publishes the results to Xray (Test Set *Kafka pipeline*).

Other useful commands:

```powershell
.\run.ps1 up kafka          # start Kafka, the consumer and Elasticsearch without running tests
.\run.ps1 up all            # the same plus Kibana and Kafka UI
.\run.ps1 status            # containers and service health
.\run.ps1 logs kafka-consumer  # follow one service's log (kafka, kafka-consumer, elasticsearch, ...)
.\run.ps1 down              # stop the containers, keep the data
.\run.ps1 clean             # stop the containers and delete their data
```

## Services

| Service | Address on your computer | Docker group | Notes |
|---|---|---|---|
| Kafka | `localhost:9092` | kafka, all | KRaft mode, no Zookeeper. Containers use `kafka:29092`. TLS, client certificates, permissions ([Security](#security)) |
| Elasticsearch | https://localhost:9200 | es, kafka, all | 8.17, single node, HTTPS and passwords ([details](../elasticsearch-tests/README.md#security)) |
| Java consumer | (no port) | kafka, all | container `lab-kafka-consumer`; `.\run.ps1 logs kafka-consumer`. Prometheus metrics on port 9404 inside Docker only ([observability](../observability/README.md)) |
| kafka-exporter | (no port) | kafka, all | container `lab-kafka-exporter`: topic offsets and the consumer group's lag for Prometheus. TLS with certificate `metrics` (Describe only) |
| es-exporter | (no port) | es, kafka, all | container `lab-es-exporter`: Elasticsearch's health and index statistics for Prometheus, as user `lab-metrics` (monitor only) |
| Kibana | http://localhost:5601 | all | HTTPS to Elasticsearch as `kibana_system`; log in as `elastic` (`elastic_password` in the lab secrets file) |
| Kafka UI | http://localhost:8081 | all | 8081 because 8080 is often taken. TLS to Kafka with the `kafka-admin` certificate |

When the group starts, a one-off `es-init` container creates the Elasticsearch users, and a one-off `kafka-init`
container creates the topics: `employee-events` (3 partitions),
`system-logs`, `user-actions`, `grpc-employee-events` and `pipeline-dead-letter` (1 partition each), and Kafka's
permissions (see [Security](#security)).

## Security

Kafka accepts only TLS connections with a client certificate signed by the lab CA (`certs/`, made by
`.\run.ps1 certs`). The certificate's name is the user Kafka's permissions (ACLs) name; anything not allowed is
denied:

| Certificate | Used by | Allowed |
|---|---|---|
| `kafka-consumer` | the Java consumer | read the four topics as group `kafka-es-consumer`; write `pipeline-dead-letter` |
| `grpc-service` | the gRPC service's Kafka publisher | write `grpc-employee-events` only |
| `robot-tests` | the Robot tests | read, write, create `employee-events`, `system-logs`, `user-actions`; read `pipeline-dead-letter`; groups `robot-*` |
| `kafka-admin` | `kafka-init`, the health check, Kafka UI | everything |

**Signed messages (HMAC).** Every message must carry an HMAC-SHA256 signature made with the shared secret
`kafka_hmac_key` from the lab secrets file, in three headers: `x-signature`, `x-key-id` (`k1`) and `x-signed-at`
(Unix seconds). The signature covers the topic, the time, the key and the value, so a message cannot be changed,
moved to another topic or replayed. The Python side signs in `security/clients.py` (`sign_message`), the Java
consumer checks in `MessageVerifier`. A message that is unsigned, badly signed or signed more than 5 minutes
before (or after) it is read is not indexed: the consumer copies it to `pipeline-dead-letter` with the headers
`x-dlq-reason` (`unsigned`, `unknown-key`, `bad-signature` or `expired`), `x-original-topic`,
`x-original-partition` and `x-original-offset`, and logs "Rejected ...". (A message produced by hand in Kafka UI
is unsigned, so it ends up there too.)

| Test | Tags | Checks |
|---|---|---|
| TC016 | security, tls | a plain-text connection is refused |
| TC017 | security, tls, authentication | a TLS connection without a client certificate is refused |
| TC018 | security, tls, authentication | a client certificate from another CA is refused |
| TC019 | security, authorization | the consumer's certificate cannot write the topics |
| TC020 | security, authorization | the gRPC service's certificate cannot read |
| TC021 | security, authorization | the tests' certificate cannot write `grpc-employee-events` |
| TC022–TC025 | security, hmac | a tampered, unsigned, wrongly signed or old message goes to `pipeline-dead-letter`, not Elasticsearch |

## What the Java consumer does

`consumer-java` is a plain Java 17+ service (Kafka client, Jackson, Java's HTTP client; no framework). It
replaced a Logstash pipeline and produces the same documents, so the tests did not change. It reads all four
topics as consumer group `kafka-es-consumer` and writes each message to the index
`kafka-messages-<topic>-<YYYY.MM.dd>`, e.g. `kafka-messages-employee-events-2026.12.23`.

| Class | Role |
|---|---|
| `App` | reads the settings, waits for Elasticsearch, starts the loop, stops cleanly on shutdown |
| `Settings` | environment variables: `KAFKA_BOOTSTRAP_SERVERS`, `KAFKA_TOPICS`, `KAFKA_GROUP_ID`, `KAFKA_SECURITY_PROTOCOL`, `KAFKA_SSL_CA_CERT`, `KAFKA_SSL_KEYSTORE`, `KAFKA_HMAC_SECRET`, `MAX_MESSAGE_AGE_SECONDS`, `DEAD_LETTER_TOPIC`, `ELASTICSEARCH_URL`, `ELASTICSEARCH_CA_CERT`, `ELASTICSEARCH_USERNAME`, `ELASTICSEARCH_PASSWORD` (password and secret never logged) |
| `KafkaToElasticsearch` | poll a batch, check signatures (rejects to the dead-letter topic), transform, bulk-index, then commit the offsets |
| `MessageVerifier` | checks a message's HMAC signature and age (unit tested, including a signature made by the Python side) |
| `EventTransformer` | message to document: the fields below, index name, document id (unit tested) |
| `ElasticsearchBulkWriter` | one `_bulk` request per batch over HTTPS, as user `kafka-consumer`; decides retry or reject from the response (unit tested) |

**Connecting to the secured Kafka.** The consumer connects with TLS (`KAFKA_SECURITY_PROTOCOL=SSL`), trusting
only the lab CA (`KAFKA_SSL_CA_CERT`), and identifies itself with `certs/kafka-consumer.pem` (`KAFKA_SSL_KEYSTORE`:
its private key and certificate in one PEM file, which the Kafka client reads directly, no Java keystore).

**Connecting to the secured Elasticsearch.** The consumer trusts only the lab CA (`ELASTICSEARCH_CA_CERT`,
mounted read-only from `certs/ca.crt`): it builds an `SSLContext` from that PEM file, and Java's HTTP client
also checks the certificate is for `elasticsearch`. Every request carries the `kafka-consumer` user's
credentials (HTTP Basic). If Elasticsearch refuses them, the log says so ("refuses user 'kafka-consumer'").

Delivery is **at least once**: offsets are committed only after Elasticsearch accepted the batch. If
Elasticsearch is down or busy, the consumer goes back to the batch's first offsets and retries with a growing
pause (up to 30 s). Each document's id is `<topic>-<partition>-<offset>`, so a re-delivered message overwrites
itself instead of creating a duplicate. Messages that are not JSON objects, and documents Elasticsearch refuses
for good (e.g. a field of the wrong type), are logged and skipped. The container is healthy once Kafka has
assigned the consumer its partitions.

On the way it:
- converts `salary` and `age` to numbers (producers may send them as text)
- adds `@timestamp`, `processed_at` and `pipeline` (`kafka-to-elasticsearch`), plus `kafka_topic`,
  `kafka_partition`, `kafka_offset` and `kafka_key`
- sets `event_type` by topic: `employee`, `system_log` or `user_action`. For `grpc-employee-events`, the gRPC
  service sets it itself: `employee_created`, `employee_updated` or `employee_deleted`
- adds `salary_category` to employee messages: `high` above 70000, otherwise `standard`

Unit tests: `mvn -f kafka-pipeline\consumer-java\pom.xml test` (JUnit 5; Jenkins runs them in the
*Build: consumer* stage). `.\run.ps1 test kafka` rebuilds the Docker image when the code changed.

### The Java Kafka client (how the tests talk to Kafka)

The Robot keywords send and read messages through Java, as the platform's own services do:

```
Robot test -> KafkaLibrary.py keyword -> java_kafka_client.py -> java lab.client.KafkaTestClient -> Kafka (TLS)
```

The client lives in the same Maven project and jar as the consumer (package `lab.client`), so it signs messages
with the consumer's own `MessageVerifier` code: the tests sign exactly as the consumer checks.

| Class | Role |
|---|---|
| `KafkaTestClient` | `produce` and `read` commands; the request is JSON on standard input, the answer JSON on standard output |
| `TestMessages` | builds each record: correctly signed, or with a deliberate problem (`tampered`, `unsigned`, `wrong secret`, `expired`) for the dead-letter tests (unit tested against the consumer's checks) |

It connects with TLS as `robot-tests` (`certs/robot-tests.pem`), the same identity and permissions as before,
and reads the signing secret from `KAFKA_HMAC_SECRET` (set from the lab secrets file), never from the command
line. `read` goes through a topic from the beginning, without a consumer group, until it has found the test's
messages (its `test_id`) or the time is up, so waiting for a dead-letter message is one call.

Each keyword call starts a short-lived JVM (about a second); a batch of messages is sent in one call.
`.\run.ps1 test kafka` builds the jar when it is missing or older than the Java sources (needs Java 17+ and
Maven); Jenkins' *Build: consumer* stage packages it. Topic administration and the negative security tests
(refused connections, denied operations) stay on the Python Kafka client, because they need deliberately
misconfigured clients.

To add a topic: add it to `KAFKA_TOPICS` of `kafka-consumer` in `docker-compose.yml` (and to `kafka-init` if it
needs a set number of partitions), and any field rules to `EventTransformer`.

## Independent tests

Every test gets its own id (`${TEST_ID}`, e.g. `tc007-3f9a1c2e`, from the Test Setup `Use Own Test Id`), sends it
in each message as `test_id`, and searches only for its own messages. No test deletes indices or counts other
tests' data, so the tests can run in any order or in parallel: `.\run.ps1 test kafka --parallel 4` runs them in 4 processes with
Pabot. In Jenkins the `PARALLEL_TESTS` parameter sets the number (default 1). On this small suite it is not
much faster: each process has to start Robot and connect first.

## Test cases

| Test | Tags | What it checks |
|---|---|---|
| TC001 | smoke, connection | Kafka is reachable |
| TC002 | setup, topics | the employee topic exists |
| TC004 | pipeline, integration, smoke | an employee event reaches Elasticsearch |
| TC007 | search, query | indexed messages can be searched by department |
| TC008 | transformation, filter | `salary_category` is high or standard |
| TC009 | topics, multiple | messages on different topics land in their own indices |
| TC010 | kafka, offset | Kafka offsets are recorded |
| TC011 | performance, volume | 50 messages are all indexed |
| TC012 | transformation, event_type | `event_type` is set per topic |
| TC013 | timestamp, metadata | timestamp fields are present |
| TC014 | e2e, integration | 10 events reach Elasticsearch with every field and the consumer's pipeline and Kafka metadata |

## Looking at the data

- **Kafka UI** (`.\run.ps1 up all`): http://localhost:8081 → Topics → `employee-events` → Messages.
  You can also produce a message there.
- **Kibana** (`.\run.ps1 up all`): http://localhost:5601 → Discover → create a data view for `kafka-messages-*`
  with `@timestamp` as the time field.
- **Elasticsearch directly**:
  ```powershell
  curl.exe --ssl-no-revoke --cacert certs\ca.crt -u "robot-tests:$((Get-Content $env:USERPROFILE\.lab\secrets.json | ConvertFrom-Json).es_tests_password)" `
      "https://localhost:9200/_cat/indices/kafka-messages-*?v"
  ```
- **Kafka from the command line** (as `kafka-admin`, with its TLS settings):
  ```powershell
  docker exec lab-kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 `
      --command-config /etc/kafka/admin-client.properties --list
  docker exec lab-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 `
      --consumer.config /etc/kafka/admin-client.properties --topic pipeline-dead-letter --from-beginning `
      --max-messages 5 --property print.headers=true
  docker exec lab-kafka /opt/kafka/bin/kafka-acls.sh --bootstrap-server localhost:9092 `
      --command-config /etc/kafka/admin-client.properties --list
  ```

## Troubleshooting

**The Docker group does not become healthy.** `.\run.ps1 status` shows which service is down, and
`.\run.ps1 logs <service>` shows why. Elasticsearch is usually the slow one; if it runs out of memory, raise
`ES_JAVA_OPTS` in `docker-compose.yml`.

**Messages do not reach Elasticsearch.**
1. Is the consumer running? `.\run.ps1 status` (container `lab-kafka-consumer`, healthy)
2. Is it indexing? `.\run.ps1 logs kafka-consumer` prints "Indexed N of N messages" per batch, and any
   skipped or retried batch.
3. Did the message reach Kafka? Use the console consumer above.
4. Is the index there? See *Elasticsearch directly* above.
5. Can the consumer log in? `.\run.ps1 logs kafka-consumer` says "refuses user 'kafka-consumer'" if not:
   `.\run.ps1 up kafka` sets the passwords again.

The first messages after startup can take a few seconds while the consumer joins its consumer group.

**Port already in use.** Another container or program is using 9092, 9200, 5601 or 8081. Stop it, or
change the port on the left of the mapping in `docker-compose.yml` (and the matching variable in
`keywords/kafka_es.robot`).

**Start again from scratch.** `.\run.ps1 clean` removes the containers and their data. The next
`.\run.ps1 test kafka` starts from empty topics and indices.
