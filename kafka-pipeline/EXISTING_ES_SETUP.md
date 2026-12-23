# Connecting to Your Existing Elasticsearch Instance

## Overview
This solution has been configured to connect to your **existing Elasticsearch instance** instead of creating a new one. Kafka messages will flow into your existing ES cluster with separate indices.

## Architecture

```
Your Existing Elasticsearch (localhost:9200)
    ↑
    | Logstash indexes data
    |
Kafka Topics → Logstash Pipeline
    ↑
    | Producers send messages
    |
Your Applications
```

## Default Configuration

The solution is pre-configured to connect to:
- **Elasticsearch**: `http://host.docker.internal:9200` (your host's localhost:9200)
- **Kibana Port**: `5602` (to avoid conflict with your existing Kibana on 5601)

### What This Means

✅ **Kafka messages will be indexed** to your existing ES at `localhost:9200`
✅ **New indices will be created** with pattern: `kafka-messages-{topic}-{date}`
✅ **No conflict** with your existing data
✅ **Optional Kibana** on port 5602 (or use your existing Kibana on 5601)

## Configuration Options

### Option 1: Using Default (Localhost ES)

If your Elasticsearch is running on `localhost:9200` (on your Windows host), **no changes needed!**

Just start the stack:
```cmd
run.bat start
```

### Option 2: Custom ES Host/Port

If your Elasticsearch is on a different host or port, update `docker-compose.yml`:

**Step 1:** Edit `docker-compose.yml`

Find the Logstash section and change:
```yaml
logstash:
  environment:
    - ELASTICSEARCH_HOSTS=http://your-es-host:9200  # Change this
```

**Step 2:** Edit `logstash/pipeline/kafka-to-es.conf`

Update the output section:
```conf
output {
  elasticsearch {
    hosts => ["http://your-es-host:9200"]  # Change this
    # ... rest of config
  }
}
```

### Option 3: ES in Docker Network

If your Elasticsearch is in another Docker network:

**Step 1:** Find your ES network
```cmd
docker inspect elasticsearch | findstr NetworkMode
```

**Step 2:** Connect Kafka to that network

Edit `docker-compose.yml`:
```yaml
networks:
  kafka-es-network:
    external: true
    name: your-es-network-name  # Change this
```

**Step 3:** Update Logstash hosts
```yaml
logstash:
  environment:
    - ELASTICSEARCH_HOSTS=http://elasticsearch:9200  # Use container name
```

### Option 4: ES with Authentication

If your Elasticsearch requires authentication:

Edit `logstash/pipeline/kafka-to-es.conf`:
```conf
output {
  elasticsearch {
    hosts => ["http://localhost:9200"]
    user => "elastic"
    password => "your-password"
    # OR use API key
    api_key => "your-api-key"
  }
}
```

## Verifying Connection

### Step 1: Start the Stack
```cmd
run.bat start
```

### Step 2: Check Logstash Logs
```cmd
run.bat logs logstash
```

Look for:
```
[INFO] Elasticsearch pool URLs updated {:changes=>{:added=>[http://host.docker.internal:9200/]}}
[INFO] Elasticsearch version determined (8.11.0)
```

### Step 3: Send Test Message
```python
from kafka import KafkaProducer
import json

producer = KafkaProducer(
    bootstrap_servers='localhost:9092',
    value_serializer=lambda v: json.dumps(v).encode('utf-8')
)

message = {'name': 'Test', 'status': 'connected'}
producer.send('test-topic', message)
producer.flush()
print("Test message sent!")
```

### Step 4: Check Your ES
```cmd
# Wait 10 seconds, then check
curl http://localhost:9200/kafka-messages-test-topic-*/_search?pretty
```

You should see your test message!

## Index Management

### View Kafka Indices

Your existing ES will have new indices with this pattern:
```
kafka-messages-employee-events-2026.01.19
kafka-messages-system-logs-2026.01.19
kafka-messages-user-actions-2026.01.19
```

**List all Kafka indices:**
```cmd
curl http://localhost:9200/_cat/indices/kafka-messages-*?v
```

### View in Your Existing Kibana

1. Open your Kibana (http://localhost:5601)
2. Go to "Stack Management" → "Index Management"
3. See new `kafka-messages-*` indices
4. Create Data View:
   - Name: `Kafka Messages`
   - Index pattern: `kafka-messages-*`
   - Timestamp field: `@timestamp`

## Troubleshooting

### Issue: Logstash Can't Connect to ES

**Error in logs:**
```
Failed to establish connection to Elasticsearch
```

**Solutions:**

1. **Check ES is running:**
   ```cmd
   curl http://localhost:9200
   ```

2. **Check from inside Logstash container:**
   ```cmd
   docker exec logstash curl http://host.docker.internal:9200
   ```

3. **If curl fails**, your ES might not be accessible from Docker:
   
   **Windows:** Ensure Docker Desktop has "Host network" enabled
   
   **Alternative:** Use your machine's IP instead:
   ```yaml
   ELASTICSEARCH_HOSTS=http://192.168.1.100:9200  # Your machine's IP
   ```

### Issue: Port Conflicts

**Kibana port 5601 in use:**
- The new Kibana is on port **5602** to avoid conflict
- Access it at: http://localhost:5602
- Or comment out the Kibana section in docker-compose.yml

**ES port 9200 in use:**
- Good! That's your existing ES
- Logstash will connect to it

### Issue: Authentication Required

If your ES requires auth, you'll see:
```
[401] security_exception
```

**Solution:** Add credentials to `logstash/pipeline/kafka-to-es.conf`:
```conf
output {
  elasticsearch {
    hosts => ["http://localhost:9200"]
    user => "elastic"
    password => "changeme"
  }
}
```

Then restart:
```cmd
docker-compose restart logstash
```

### Issue: Network Not Reachable

**Error:**
```
Network is unreachable
```

**Solution:** Check Docker network settings

1. Find your ES container network:
   ```cmd
   docker inspect elasticsearch
   ```

2. Add that network to docker-compose.yml:
   ```yaml
   networks:
     kafka-es-network:
       external: true
       name: elk  # Your ES network name
   ```

## Data Isolation

Your Kafka data is **completely isolated** from your existing ES data:

✅ **Separate indices**: All Kafka data goes to `kafka-messages-*` indices
✅ **No conflicts**: Your existing indices are untouched
✅ **Easy cleanup**: Delete `kafka-messages-*` indices to remove all Kafka data

### Cleaning Up Kafka Data

Remove all Kafka indices from your ES:
```cmd
curl -X DELETE http://localhost:9200/kafka-messages-*
```

This won't affect any of your existing data.

## Testing Connection

### Quick Test Script

Save as `test_connection.py`:
```python
from elasticsearch import Elasticsearch
from kafka import KafkaProducer
import json
import time

# Test ES connection
print("Testing Elasticsearch connection...")
es = Elasticsearch(['http://localhost:9200'])
print(f"✓ ES Cluster: {es.info()['cluster_name']}")

# Test Kafka connection
print("\nTesting Kafka connection...")
producer = KafkaProducer(
    bootstrap_servers='localhost:9092',
    value_serializer=lambda v: json.dumps(v).encode('utf-8')
)
print("✓ Kafka connected")

# Send test message
print("\nSending test message...")
message = {'test': 'connection', 'timestamp': time.time()}
producer.send('connection-test', message)
producer.flush()
print("✓ Message sent")

# Wait for Logstash
print("\nWaiting for Logstash to process (15 seconds)...")
time.sleep(15)

# Check ES
print("\nChecking Elasticsearch...")
result = es.search(index='kafka-messages-connection-test-*')
if result['hits']['total']['value'] > 0:
    print("✓ SUCCESS! Message found in Elasticsearch")
    print(f"  Message: {result['hits']['hits'][0]['_source']}")
else:
    print("✗ No messages found yet. Check Logstash logs.")
```

Run it:
```cmd
pip install elasticsearch kafka-python
python test_connection.py
```

## Best Practices

1. **Use index templates** - Define mappings for `kafka-messages-*` pattern
2. **Set retention policy** - Configure ILM for old Kafka indices
3. **Monitor ES cluster health** - Watch for increased load
4. **Separate Kibana spaces** - Create a "Kafka" space for organization
5. **Use ES user with limited permissions** - Create dedicated "logstash_writer" user

## Summary

✅ Your existing Elasticsearch is **ready to receive Kafka messages**
✅ New indices will be created as: `kafka-messages-{topic}-{date}`
✅ Your existing data is **completely isolated** and safe
✅ You can use your existing Kibana or the new one on port 5602
✅ Easy to remove Kafka data anytime

**Next Steps:**
1. Start the stack: `run.bat start`
2. Check Logstash logs: `run.bat logs logstash`
3. Send test message (see above)
4. View in your Kibana!
