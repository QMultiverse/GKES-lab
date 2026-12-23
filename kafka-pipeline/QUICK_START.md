# Kafka-Elasticsearch Integration - Quick Start

## 🚀 What You Have

A complete data pipeline that **integrates with your existing Elasticsearch**:
- ✅ Apache Kafka (distributed streaming)
- ✅ **Connects to your existing Elasticsearch on localhost:9200**
- ✅ Logstash (data transformation)
- ✅ Kibana on port 5602 (optional - or use your existing Kibana)
- ✅ Kafka UI (management)
- ✅ Robot Framework tests (15 test cases)

**Important:** This solution uses your **existing Elasticsearch instance**. No new ES container is created!

## ⚡ Quick Start (3 Steps)

### Step 1: Ensure Elasticsearch is Running & Start Kafka Stack

**First, check your existing ES:**
```cmd
curl http://localhost:9200
```

**Then start Kafka components:**
```cmd
# Windows
run.bat start

# Linux/Mac
chmod +x run.sh
./run.sh start
```

**This starts:** Kafka, Zookeeper, Logstash, Kafka UI (optional Kibana on port 5602)
**This connects to:** Your existing Elasticsearch at localhost:9200

**Wait 1-2 minutes** for services to start.

### Step 2: Verify Everything is Running
```cmd
# Windows
run.bat status

# Linux/Mac
./run.sh status
```

You should see:
- ✅ Zookeeper - Up
- ✅ Kafka - Up
- ✅ Logstash - Up
- ✅ Kafka UI - Up
- ✅ Kibana (optional) - Up on port 5602
- ✅ Your Elasticsearch - Responding at http://localhost:9200

### Step 3: Run Tests
```cmd
pip install -r requirements.txt
robot tests/kafka_es_pipeline_tests.robot
```

## 🎯 Access Points

| Service | URL | Use For |
|---------|-----|---------|
| **Your Elasticsearch** | http://localhost:9200 | Existing ES instance |
| **Your Kibana** | http://localhost:5601 | Your existing Kibana |
| **New Kibana (optional)** | http://localhost:5602 | Alternative Kibana |
| **Kafka UI** | http://localhost:8080 | Topic management |
| **Logstash** | http://localhost:9600 | Pipeline stats |

**Note:** Kafka data will appear in your existing Elasticsearch with index pattern `kafka-messages-*`

## 📊 See It In Action

### 1. Send Message to Kafka (Python)
```python
from kafka import KafkaProducer
import json

producer = KafkaProducer(
    bootstrap_servers='localhost:9092',
    value_serializer=lambda v: json.dumps(v).encode('utf-8')
)

message = {
    'name': 'John Doe',
    'age': 30,
    'department': 'Engineering',
    'salary': 75000
}

producer.send('employee-events', message)
producer.flush()
print("Message sent!")
```

### 2. View in Kafka UI
1. Open http://localhost:8080
2. Click "Topics" → "employee-events"
3. See your message!

### 3. Check Elasticsearch
```cmd
# Wait 5-10 seconds for Logstash to process
curl http://localhost:9200/kafka-messages-employee-events-*/_search?pretty
```

### 4. Visualize in Kibana
1. Open http://localhost:5601
2. Click "Discover"
3. Create data view: `kafka-messages-*`
4. See your data in real-time!

## 🔧 Common Commands

### View Logs
```cmd
# All services
run.bat logs

# Specific service
run.bat logs logstash
run.bat logs kafka
```

### Check Kafka Topics
```cmd
docker exec kafka kafka-topics --list --bootstrap-server localhost:9092
```

### Check Elasticsearch Indices
```cmd
curl http://localhost:9200/_cat/indices?v
```

### Stop Everything
```cmd
run.bat stop
```

### Clean Up All Data
```cmd
run.bat clean
```

## 📝 Test Cases

The test suite includes 15 test cases:

| # | Test | What It Does |
|---|------|--------------|
| TC001 | Connection | Verify Kafka connectivity |
| TC002 | Topic Creation | Create test topics |
| TC003 | Single Message | Produce one message |
| TC004 | **Pipeline E2E** | Kafka → Logstash → ES |
| TC005 | Multiple Messages | Batch production |
| TC006 | Metadata | Verify Logstash enrichment |
| TC007 | Search | Query by department |
| TC008 | Transformation | Salary categorization |
| TC009 | Multiple Topics | Handle different topics |
| TC010 | Offset Tracking | Kafka offset verification |
| TC011 | High Volume | 50 messages test |
| TC012 | Event Types | Type classification |
| TC013 | Timestamps | Time field verification |
| TC014 | Complete E2E | Full pipeline test |
| TC015 | Index Naming | Index pattern check |

### Run Specific Tests
```cmd
# Smoke tests
robot --include smoke tests/kafka_es_pipeline_tests.robot

# Integration tests
robot --include integration tests/kafka_es_pipeline_tests.robot

# Performance tests
robot --include performance tests/kafka_es_pipeline_tests.robot
```

## 🎨 Data Flow

```
1. Producer → Kafka Topic
   ↓
2. Kafka stores in partitions
   ↓
3. Logstash consumes from Kafka
   ↓
4. Logstash transforms data
   ↓
5. Logstash indexes to Elasticsearch
   ↓
6. View in Kibana
```

## 💡 What Logstash Does

Automatically adds these fields to every message:

- `processed_at` - When Logstash processed it
- `pipeline` - Pipeline identifier
- `kafka_partition` - Source Kafka partition
- `kafka_offset` - Message offset
- `event_type` - Message classification
- `salary_category` - For employee events (high/standard)

## 🐛 Troubleshooting

### Services Won't Start
```cmd
# Check Docker
docker ps -a

# View logs
run.bat logs

# Restart
run.bat stop
run.bat start
```

### Messages Not Appearing in ES
1. **Check Logstash logs:**
   ```cmd
   run.bat logs logstash
   ```

2. **Verify Kafka has messages:**
   ```cmd
   docker exec kafka kafka-console-consumer --topic employee-events --bootstrap-server localhost:9092 --from-beginning --max-messages 5
   ```

3. **Check ES indices:**
   ```cmd
   curl http://localhost:9200/_cat/indices?v
   ```

### Tests Fail
1. **Verify all services running:**
   ```cmd
   run.bat status
   ```

2. **Check connectivity:**
   - Elasticsearch: http://localhost:9200/_cluster/health
   - Kafka UI: http://localhost:8080

3. **Wait longer** - First message can take 10-20 seconds

## 📚 Examples

### Produce Message via Python
```python
from libraries.KafkaLibrary import KafkaLibrary

kafka = KafkaLibrary()
kafka.connect_to_kafka('localhost:9092')

message = {'name': 'Test', 'age': 25, 'department': 'IT', 'salary': 60000}
kafka.produce_message('employee-events', message)

kafka.disconnect_from_kafka()
```

### Search in Elasticsearch
```python
from libraries.ElasticsearchVerificationLibrary import ElasticsearchVerificationLibrary

es = ElasticsearchVerificationLibrary()
es.connect_to_elasticsearch('localhost', 9200)

messages = es.search_kafka_messages('kafka-messages-employee-events-*')
print(f"Found {len(messages)} messages")

es.disconnect_from_elasticsearch()
```

## 🎓 Key Concepts

### Kafka Topics
- **Logical channels** for messages
- Messages stay in topic for retention period
- Multiple consumers can read same topic

### Elasticsearch Indices
- **Storage containers** for documents
- Organized by date: `kafka-messages-{topic}-{date}`
- Searchable and aggregatable

### Logstash Pipeline
- **Transforms data** between Kafka and ES
- Enriches messages with metadata
- Routes to correct indices

## 🔥 Pro Tips

1. **Use Kafka UI** - Easiest way to manage topics
2. **Check Logstash logs first** - Most issues are here
3. **Wait for processing** - Give it 10-20 seconds
4. **Use data views in Kibana** - Better than index patterns
5. **Monitor ES health** - Keep it green

## 📞 Next Steps

1. ✅ Start the stack
2. ✅ Run tests to verify everything works
3. ✅ Send test messages
4. ✅ View in Kibana
5. ✅ Explore Kafka UI
6. ✅ Read the full README for advanced features

---

**Ready!** Run `run.bat start` and you're good to go! 🚀
