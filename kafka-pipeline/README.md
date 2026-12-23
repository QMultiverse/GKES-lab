# Kafka-Elasticsearch Integration with Robot Framework Tests

## Overview
Complete end-to-end data pipeline integrating Apache Kafka with Elasticsearch using Logstash, with comprehensive Robot Framework test automation.

**Architecture:**
```
Data Sources → Kafka Topics → Logstash Pipeline → Elasticsearch Indices → Kibana Dashboards
```

**Tech Stack:**
- **Apache Kafka** - Distributed streaming platform
- **Apache Zookeeper** - Kafka coordination service
- **Logstash** - Data processing pipeline
- **Elasticsearch** - Search and analytics engine
- **Kibana** - Data visualization
- **Kafka UI** - Web-based Kafka management
- **Robot Framework** - Test automation
- **Python** - Client libraries

## Project Structure
```
kafka-es-integration/
├── docker-compose.yml          # All services configuration
├── logstash/
│   └── pipeline/
│       └── kafka-to-es.conf   # Logstash pipeline config
├── libraries/
│   ├── KafkaLibrary.py        # Kafka operations
│   └── ElasticsearchVerificationLibrary.py  # ES verification
├── keywords/
│   └── kafka_es.robot         # Reusable keywords
├── tests/
│   └── kafka_es_pipeline_tests.robot  # 15 test cases
├── requirements.txt           # Python dependencies
├── run.bat                    # Windows startup script
├── run.sh                     # Linux/Mac startup script
└── README.md                  # This file
```

## Quick Start

### Prerequisites
- Docker Desktop installed and running
- Python 3.8+

### Step 1: Start the Stack
```cmd
# Windows
run.bat start

# Linux/Mac
chmod +x run.sh
./run.sh start
```

This starts all services:
- **Zookeeper** on port 2181
- **Kafka** on port 9092
- **Elasticsearch** on port 9200
- **Kibana** on port 5601
- **Logstash** on ports 5000, 9600
- **Kafka UI** on port 8080

**Wait 1-2 minutes** for all services to be ready.

### Step 2: Verify Services
```cmd
# Windows
run.bat status

# Linux/Mac
./run.sh status
```

Expected output shows all services "Up" and healthy.

### Step 3: Install Python Dependencies
```cmd
pip install -r requirements.txt
```

### Step 4: Run Tests
```cmd
# Windows
run.bat test

# Linux/Mac
./run.sh test
```

## Service Access

| Service | URL | Purpose |
|---------|-----|---------|
| Elasticsearch | http://localhost:9200 | Search and analytics API |
| Kibana | http://localhost:5601 | Data visualization |
| Kafka UI | http://localhost:8080 | Kafka management interface |
| Logstash | http://localhost:9600 | Pipeline monitoring |

## Data Flow

### How It Works

1. **Producer** sends JSON messages to Kafka topic
2. **Kafka** stores messages in topic partitions
3. **Logstash** consumes messages from Kafka topics
4. **Logstash** transforms data (adds metadata, enriches fields)
5. **Logstash** indexes messages to Elasticsearch
6. **Elasticsearch** stores and indexes data
7. **Kibana** visualizes data in dashboards

### Index Naming

Messages are automatically indexed to Elasticsearch with this pattern:
```
kafka-messages-{topic-name}-{YYYY.MM.dd}
```

Examples:
- `kafka-messages-employee-events-2026.01.19`
- `kafka-messages-system-logs-2026.01.19`
- `kafka-messages-user-actions-2026.01.19`

## Logstash Pipeline

### Features

The Logstash pipeline (`logstash/pipeline/kafka-to-es.conf`) automatically:

✅ Consumes from multiple Kafka topics
✅ Adds processing timestamp
✅ Adds Kafka metadata (partition, offset, key)
✅ Enriches data based on message content
✅ Routes to topic-specific indices
✅ Adds event type classification

### Supported Topics

Default topics configured:
- `employee-events` - Employee data updates
- `system-logs` - Application/system logs  
- `user-actions` - User activity tracking

### Data Enrichment

**Employee Events:**
- Adds `salary_category` field (high/standard based on salary > 70000)
- Adds `event_type: employee`

**All Messages:**
- `processed_at` - Processing timestamp
- `pipeline` - Pipeline identifier
- `kafka_partition` - Source partition
- `kafka_offset` - Message offset
- `kafka_key` - Message key

## Testing

### Test Suite Overview

**15 comprehensive test cases covering:**

| Test | Category | Description |
|------|----------|-------------|
| TC001 | Connection | Verify Kafka connectivity |
| TC002 | Setup | Create topics |
| TC003 | Produce | Single message production |
| TC004 | Integration | End-to-end message flow |
| TC005 | Volume | Multiple messages |
| TC006 | Metadata | Logstash pipeline metadata |
| TC007 | Search | Department-based queries |
| TC008 | Transformation | Salary category enrichment |
| TC009 | Topics | Multiple topic handling |
| TC010 | Tracking | Kafka offset tracking |
| TC011 | Performance | High volume (50 messages) |
| TC012 | Classification | Event type fields |
| TC013 | Timestamps | Timestamp verification |
| TC014 | E2E | Complete pipeline test |
| TC015 | Indexing | Index naming patterns |

### Running Tests

**All tests:**
```cmd
robot tests/kafka_es_pipeline_tests.robot
```

**Specific test:**
```cmd
robot --test "TC004*" tests/kafka_es_pipeline_tests.robot
```

**By tag:**
```cmd
robot --include smoke tests/kafka_es_pipeline_tests.robot
robot --include integration tests/kafka_es_pipeline_tests.robot
robot --include performance tests/kafka_es_pipeline_tests.robot
```

**Generate reports:**
```cmd
robot --outputdir results tests/kafka_es_pipeline_tests.robot
start results\report.html
```

## Manual Testing

### Using Python

```python
from libraries.KafkaLibrary import KafkaLibrary
from libraries.ElasticsearchVerificationLibrary import ElasticsearchVerificationLibrary

# Connect to Kafka
kafka = KafkaLibrary()
kafka.connect_to_kafka('localhost:9092')

# Produce message
message = {
    'name': 'John Doe',
    'age': 30,
    'department': 'Engineering',
    'salary': 75000
}
kafka.produce_message('employee-events', message)

# Connect to Elasticsearch
es = ElasticsearchVerificationLibrary()
es.connect_to_elasticsearch('localhost', 9200)

# Wait and verify
messages = es.wait_for_kafka_messages_in_elasticsearch(
    'kafka-messages-employee-events-*',
    expected_count=1,
    timeout=60
)

print(f"Found {len(messages)} messages in Elasticsearch")
print(messages[0])
```

### Using Kafka UI

1. Open http://localhost:8080
2. Navigate to Topics
3. Click on `employee-events`
4. Use "Produce Message" to send test data
5. View messages in "Messages" tab

### Using Kibana

1. Open http://localhost:5601
2. Go to "Discover"
3. Create Data View:
   - Name: `kafka-messages-*`
   - Index pattern: `kafka-messages-*`
   - Timestamp field: `@timestamp`
4. View real-time messages

## Configuration

### Adding New Topics

**Step 1:** Update Logstash config (`logstash/pipeline/kafka-to-es.conf`):
```conf
input {
  kafka {
    topics => ["employee-events", "system-logs", "user-actions", "new-topic"]
    # ... other config ...
  }
}
```

**Step 2:** Restart Logstash:
```cmd
docker-compose restart logstash
```

**Step 3:** Produce messages to new topic:
```python
kafka.produce_message('new-topic', {'data': 'test'})
```

### Customizing Data Transformation

Edit `logstash/pipeline/kafka-to-es.conf` filter section:

```conf
filter {
  if [@metadata][kafka][topic] == "new-topic" {
    mutate {
      add_field => { "custom_field" => "custom_value" }
    }
  }
}
```

### Changing Kafka Configuration

Edit `docker-compose.yml` kafka environment variables:

```yaml
environment:
  KAFKA_LOG_RETENTION_HOURS: 168  # 7 days
  KAFKA_AUTO_CREATE_TOPICS_ENABLE: "true"
```

## Monitoring

### View Logs

**All services:**
```cmd
run.bat logs
```

**Specific service:**
```cmd
run.bat logs logstash
run.bat logs kafka
run.bat logs elasticsearch
```

### Check Logstash Stats

```cmd
curl http://localhost:9600/_node/stats?pretty
```

### Check Elasticsearch Health

```cmd
curl http://localhost:9200/_cluster/health?pretty
curl http://localhost:9200/_cat/indices?v
```

### Check Kafka Topics

```cmd
docker exec kafka kafka-topics --list --bootstrap-server localhost:9092
```

## Troubleshooting

### Issue: Services won't start

**Check Docker:**
```cmd
docker ps -a
docker-compose ps
```

**View logs:**
```cmd
run.bat logs
```

**Common fix - restart:**
```cmd
run.bat stop
run.bat start
```

### Issue: Messages not appearing in Elasticsearch

**1. Check Logstash is consuming:**
```cmd
run.bat logs logstash
```

Look for: `[INFO] Consumed ... messages`

**2. Check Elasticsearch indices:**
```cmd
curl http://localhost:9200/_cat/indices?v
```

**3. Verify topic exists:**
```cmd
docker exec kafka kafka-topics --list --bootstrap-server localhost:9092
```

**4. Check Logstash pipeline status:**
```cmd
curl http://localhost:9600/_node/stats/pipelines?pretty
```

### Issue: Tests failing

**1. Verify services are running:**
```cmd
run.bat status
```

**2. Check connectivity:**
```python
# Test Kafka
from kafka import KafkaProducer
producer = KafkaProducer(bootstrap_servers='localhost:9092')

# Test Elasticsearch
import requests
requests.get('http://localhost:9200').json()
```

**3. Check service health:**
- Elasticsearch: http://localhost:9200/_cluster/health
- Kafka UI: http://localhost:8080
- Logstash: http://localhost:9600

### Issue: Port conflicts

If ports are in use, modify `docker-compose.yml`:

```yaml
ports:
  - "9093:9092"  # Change external port
```

## Performance Tuning

### Kafka Settings

```yaml
# docker-compose.yml
environment:
  KAFKA_NUM_PARTITIONS: 3  # More partitions = more parallelism
  KAFKA_LOG_RETENTION_HOURS: 168
```

### Logstash Settings

```yaml
# docker-compose.yml
environment:
  LS_JAVA_OPTS: "-Xms512m -Xmx512m"  # Increase for high throughput
```

```conf
# logstash/pipeline/kafka-to-es.conf
input {
  kafka {
    consumer_threads => 5  # Increase parallel consumers
  }
}
```

### Elasticsearch Settings

```yaml
# docker-compose.yml
environment:
  ES_JAVA_OPTS: "-Xms1g -Xmx1g"  # Increase for large datasets
```

## Data Cleanup

### Remove All Data

```cmd
run.bat clean
```

This stops all services and removes all volumes (data).

### Remove Specific Indices

```cmd
curl -X DELETE http://localhost:9200/kafka-messages-employee-events-*
```

### Reset Kafka Topics

```cmd
docker exec kafka kafka-topics --delete --topic employee-events --bootstrap-server localhost:9092
```

## Best Practices

1. **Use meaningful topic names** - Include business domain
2. **Enable message keys** - For Kafka partitioning
3. **Monitor Logstash lag** - Check consumer lag regularly
4. **Set retention policies** - Configure data lifecycle
5. **Use index templates** - Define mappings upfront
6. **Test data transformations** - Verify filters work correctly
7. **Monitor resource usage** - Check Docker stats
8. **Backup Elasticsearch** - Use snapshots for production

## Architecture Benefits

✅ **Scalability** - Kafka handles high throughput
✅ **Decoupling** - Services communicate via events
✅ **Reliability** - Kafka persistence ensures no data loss
✅ **Real-time** - Near-instant data availability
✅ **Flexibility** - Easy to add new consumers/topics
✅ **Monitoring** - Built-in observability

## Use Cases

### Real-time Analytics
- Stream user events to Kafka
- Process with Logstash
- Analyze in Elasticsearch
- Visualize in Kibana

### Log Aggregation
- Collect logs from multiple services
- Centralize in Kafka topics
- Parse and enrich with Logstash
- Search in Elasticsearch

### Event-Driven Architecture
- Microservices publish events to Kafka
- Logstash transforms and routes
- Elasticsearch stores for querying
- Kibana provides insights

## License
Internal use only - Company confidential
