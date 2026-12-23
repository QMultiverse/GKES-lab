# Kafka → Logstash → Elasticsearch pipeline

Robot Framework tests for a streaming pipeline: JSON messages produced to Kafka are consumed by Logstash,
enriched, and indexed in Elasticsearch. For the shortest path to a green run, see [QUICK_START.md](QUICK_START.md).

```
Producer (tests / gRPC service) ──▶ Kafka topics ──▶ Logstash (enrich) ──▶ Elasticsearch  kafka-messages-<topic>-<date>
```

The services run from the lab's shared **root `docker-compose.yml`**. This folder holds the Logstash pipeline,
the Robot libraries and keywords, and the tests.

```
kafka-pipeline/
├── logstash/pipeline/kafka-to-es.conf           Logstash pipeline (mounted into the container)
├── libraries/KafkaLibrary.py                    produce, consume, topics
├── libraries/ElasticsearchVerificationLibrary.py  find and check the indexed messages
├── keywords/kafka_es.robot                      reusable keywords
└── tests/kafka_es_pipeline_tests.robot          15 test cases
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
.\run.ps1 up kafka          # start Kafka, Logstash and Elasticsearch without running tests
.\run.ps1 up all            # the same plus Kibana and Kafka UI
.\run.ps1 status            # containers and service health
.\run.ps1 logs logstash     # follow one service's log (kafka, logstash, elasticsearch, ...)
.\run.ps1 down              # stop the containers, keep the data
.\run.ps1 clean             # stop the containers and delete their data
```

## Services

| Service | Address on your computer | Docker group | Notes |
|---|---|---|---|
| Kafka | `localhost:9092` | kafka, all | KRaft mode, no Zookeeper. Containers use `kafka:29092` |
| Elasticsearch | http://localhost:9200 | es, kafka, all | 8.17, single node, security off |
| Logstash API | http://localhost:9600 | kafka, all | pipeline stats |
| Kibana | http://localhost:5601 | all | |
| Kafka UI | http://localhost:8081 | all | 8081 because 8080 is often taken |

When the group starts, a one-off `kafka-init` container creates the topics: `employee-events` (3 partitions),
`system-logs`, `user-actions` and `grpc-employee-events` (1 partition each).

## What Logstash does

`logstash/pipeline/kafka-to-es.conf` reads all four topics and writes each message to the index
`kafka-messages-<topic>-<YYYY.MM.dd>`, e.g. `kafka-messages-employee-events-2026.12.23`.

On the way it:
- converts `salary` and `age` to numbers (producers may send them as text)
- adds `processed_at` and `pipeline`, plus `kafka_partition`, `kafka_offset` and `kafka_key`
- sets `event_type` by topic: `employee`, `system_log` or `user_action`. For `grpc-employee-events`, the gRPC
  service sets it itself: `employee_created`, `employee_updated` or `employee_deleted`
- adds `salary_category` to employee messages: `high` above 70000, otherwise `standard`

To add a topic: add it to `topics` in the input section (and to `kafka-init` in `docker-compose.yml` if it
needs a set number of partitions), add any filter rules, then restart Logstash:
`docker compose --profile kafka restart logstash`.

## Test cases

| Test | Tags | What it checks |
|---|---|---|
| TC001 | smoke, connection | Kafka is reachable |
| TC002 | setup, topics | the employee topic exists |
| TC003 | produce, single | one employee event is produced |
| TC004 | pipeline, integration, smoke | that event reaches Elasticsearch |
| TC005 | produce, multiple, pipeline | several events reach Elasticsearch |
| TC006 | pipeline, metadata | Logstash adds its metadata fields |
| TC007 | search, query | indexed messages can be searched by department |
| TC008 | transformation, filter | `salary_category` is high or standard |
| TC009 | topics, multiple | messages on different topics land in their own indices |
| TC010 | kafka, offset | Kafka offsets are recorded |
| TC011 | performance, volume | 50 messages are all indexed |
| TC012 | transformation, event_type | `event_type` is set per topic |
| TC013 | timestamp, metadata | timestamp fields are present |
| TC014 | e2e, integration | the complete flow for one message |
| TC015 | index, naming | indices follow `kafka-messages-<topic>-<date>` |

## Looking at the data

- **Kafka UI** (`.\run.ps1 up all`): http://localhost:8081 → Topics → `employee-events` → Messages.
  You can also produce a message there.
- **Kibana** (`.\run.ps1 up all`): http://localhost:5601 → Discover → create a data view for `kafka-messages-*`
  with `@timestamp` as the time field.
- **Elasticsearch directly**:
  ```powershell
  curl.exe "http://localhost:9200/_cat/indices/kafka-messages-*?v"
  curl.exe "http://localhost:9200/kafka-messages-employee-events-*/_search?pretty&size=5"
  ```
- **Kafka from the command line**:
  ```powershell
  docker exec lab-kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list
  docker exec lab-kafka /opt/kafka/bin/kafka-console-consumer.sh --bootstrap-server localhost:9092 `
      --topic employee-events --from-beginning --max-messages 5
  ```

## Troubleshooting

**The Docker group does not become healthy.** `.\run.ps1 status` shows which service is down, and
`.\run.ps1 logs <service>` shows why. Elasticsearch is usually the slow one; if it runs out of memory, raise
`ES_JAVA_OPTS` in `docker-compose.yml`.

**Messages do not reach Elasticsearch.**
1. Is Logstash running its pipeline? `curl.exe http://localhost:9600/_node/pipelines/main?pretty`
2. Is it consuming? `.\run.ps1 logs logstash` prints each event it indexes.
3. Did the message reach Kafka? Use the console consumer above.
4. Is the index there? `curl.exe "http://localhost:9200/_cat/indices/kafka-messages-*?v"`

The first message after startup can take 10 to 20 seconds while Logstash joins its consumer group.

**Port already in use.** Another container or program is using 9092, 9200, 9600, 5601 or 8081. Stop it, or
change the port on the left of the mapping in `docker-compose.yml` (and the matching variable in
`keywords/kafka_es.robot`).

**Start again from scratch.** `.\run.ps1 clean` removes the containers and their data. The next
`.\run.ps1 test kafka` starts from empty topics and indices.
