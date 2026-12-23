"""
Kafka Library for Robot Framework
Provides keywords for Kafka producer and consumer operations
"""

from kafka import KafkaProducer, KafkaConsumer, KafkaAdminClient
from kafka.admin import NewTopic
from kafka.errors import KafkaError
from robot.api import logger
import json
import time
from typing import List, Dict, Any


class KafkaLibrary:
    """Library for Apache Kafka operations"""
    
    ROBOT_LIBRARY_SCOPE = 'GLOBAL'
    
    def __init__(self):
        """Initialize the library"""
        self.producer = None
        self.consumer = None
        self.admin_client = None
        self.bootstrap_servers = None
        
    def log_both(self, message):
        """Helper to log to both console and log file"""
        logger.info(message)
        logger.console(message)
    
    def connect_to_kafka(self, bootstrap_servers='localhost:9092'):
        """
        Connect to Kafka cluster
        
        Args:
            bootstrap_servers: Kafka bootstrap servers (default: localhost:9092)
            
        Example:
            | Connect To Kafka | localhost:9092 |
        """
        self.bootstrap_servers = bootstrap_servers
        
        try:
            # Create admin client
            self.admin_client = KafkaAdminClient(
                bootstrap_servers=bootstrap_servers,
                client_id='robot-framework-admin'
            )
            
            # Create producer
            self.producer = KafkaProducer(
                bootstrap_servers=bootstrap_servers,
                value_serializer=lambda v: json.dumps(v).encode('utf-8'),
                key_serializer=lambda k: k.encode('utf-8') if k else None,
                acks='all',
                retries=3
            )
            
            self.log_both(f"Successfully connected to Kafka at {bootstrap_servers}")
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to connect to Kafka: {str(e)}")
            raise
    
    def disconnect_from_kafka(self):
        """
        Disconnect from Kafka
        
        Example:
            | Disconnect From Kafka |
        """
        if self.producer:
            self.producer.close()
            self.log_both("Kafka producer closed")
            
        if self.consumer:
            self.consumer.close()
            self.log_both("Kafka consumer closed")
            
        if self.admin_client:
            self.admin_client.close()
            self.log_both("Kafka admin client closed")
    
    def create_topic(self, topic_name, num_partitions=1, replication_factor=1):
        """
        Create a Kafka topic
        
        Args:
            topic_name: Name of the topic
            num_partitions: Number of partitions (default: 1)
            replication_factor: Replication factor (default: 1)
            
        Example:
            | Create Topic | employee-events | 3 | 1 |
        """
        if not self.admin_client:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            topic = NewTopic(
                name=topic_name,
                num_partitions=num_partitions,
                replication_factor=replication_factor
            )
            
            self.admin_client.create_topics([topic])
            self.log_both(f"Created topic '{topic_name}' with {num_partitions} partitions")
            
            # Wait a bit for topic to be ready
            time.sleep(2)
            
        except Exception as e:
            # The stack pre-creates the pipeline topics (kafka-init in docker-compose.yml), so "already exists" is fine
            if "TopicExistsException" in str(e) or "TopicAlreadyExists" in type(e).__name__:
                self.log_both(f"Topic '{topic_name}' already exists")
            else:
                self.log_both(f"ERROR: Failed to create topic: {str(e)}")
                raise
    
    def delete_topic(self, topic_name):
        """
        Delete a Kafka topic
        
        Args:
            topic_name: Name of the topic to delete
            
        Example:
            | Delete Topic | employee-events |
        """
        if not self.admin_client:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            self.admin_client.delete_topics([topic_name])
            self.log_both(f"Deleted topic '{topic_name}'")
            time.sleep(2)
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to delete topic: {str(e)}")
            raise
    
    def list_topics(self):
        """
        List all Kafka topics
        
        Returns:
            List of topic names
            
        Example:
            | ${topics}= | List Topics |
        """
        if not self.admin_client:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            topics = self.admin_client.list_topics()
            self.log_both(f"Found {len(topics)} topics")
            return list(topics)
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to list topics: {str(e)}")
            raise
    
    def produce_message(self, topic, message, key=None):
        """
        Produce a message to Kafka topic
        
        Args:
            topic: Topic name
            message: Message to send (dict will be JSON serialized)
            key: Optional message key
            
        Example:
            | ${message}= | Create Dictionary | name=John | age=30 |
            | Produce Message | employee-events | ${message} |
        """
        if not self.producer:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            future = self.producer.send(topic, value=message, key=key)
            record_metadata = future.get(timeout=10)
            
            self.log_both(
                f"Produced message to topic '{topic}' "
                f"[partition: {record_metadata.partition}, offset: {record_metadata.offset}]"
            )
            
            return {
                'topic': record_metadata.topic,
                'partition': record_metadata.partition,
                'offset': record_metadata.offset
            }
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to produce message: {str(e)}")
            raise
    
    def produce_multiple_messages(self, topic, messages):
        """
        Produce multiple messages to Kafka topic
        
        Args:
            topic: Topic name
            messages: List of messages (dicts will be JSON serialized)
            
        Returns:
            Number of messages produced
            
        Example:
            | ${messages}= | Create List | ${msg1} | ${msg2} | ${msg3} |
            | ${count}= | Produce Multiple Messages | employee-events | ${messages} |
        """
        if not self.producer:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            count = 0
            for message in messages:
                self.producer.send(topic, value=message)
                count += 1
            
            self.producer.flush()
            self.log_both(f"Produced {count} messages to topic '{topic}'")
            
            return count
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to produce messages: {str(e)}")
            raise
    
    def consume_messages(self, topic, timeout_ms=5000, max_messages=10):
        """
        Consume messages from Kafka topic
        
        Args:
            topic: Topic name
            timeout_ms: Timeout in milliseconds (default: 5000)
            max_messages: Maximum number of messages to consume (default: 10)
            
        Returns:
            List of consumed messages
            
        Example:
            | ${messages}= | Consume Messages | employee-events | 10000 | 5 |
        """
        if not self.bootstrap_servers:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            consumer = KafkaConsumer(
                topic,
                bootstrap_servers=self.bootstrap_servers,
                auto_offset_reset='earliest',
                enable_auto_commit=True,
                group_id='robot-test-consumer',
                value_deserializer=lambda m: json.loads(m.decode('utf-8')),
                consumer_timeout_ms=timeout_ms
            )
            
            messages = []
            for message in consumer:
                messages.append({
                    'topic': message.topic,
                    'partition': message.partition,
                    'offset': message.offset,
                    'key': message.key.decode('utf-8') if message.key else None,
                    'value': message.value,
                    'timestamp': message.timestamp
                })
                
                if len(messages) >= max_messages:
                    break
            
            consumer.close()
            self.log_both(f"Consumed {len(messages)} messages from topic '{topic}'")
            
            return messages
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to consume messages: {str(e)}")
            raise
    
    def get_topic_partitions(self, topic):
        """
        Get number of partitions for a topic
        
        Args:
            topic: Topic name
            
        Returns:
            Number of partitions
            
        Example:
            | ${partitions}= | Get Topic Partitions | employee-events |
        """
        if not self.admin_client:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")
        
        try:
            metadata = self.admin_client.describe_topics([topic])
            topic_info = metadata[0]
            # kafka-python 3 returns dicts; older versions returned objects
            partition_list = topic_info['partitions'] if isinstance(topic_info, dict) else topic_info.partitions
            partitions = len(partition_list)
            self.log_both(f"Topic '{topic}' has {partitions} partitions")
            return partitions
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to get topic partitions: {str(e)}")
            raise
    
    def topic_should_exist(self, topic_name):
        """
        Verify that a topic exists
        
        Args:
            topic_name: Topic name
            
        Example:
            | Topic Should Exist | employee-events |
        """
        topics = self.list_topics()
        
        if topic_name not in topics:
            raise AssertionError(f"Topic '{topic_name}' does not exist")
        
        self.log_both(f"Topic '{topic_name}' exists")
    
    def message_should_contain_field(self, message, field_name):
        """
        Verify that a message contains a specific field
        
        Args:
            message: Message dictionary
            field_name: Field name to check
            
        Example:
            | ${messages}= | Consume Messages | employee-events |
            | ${msg}= | Get From List | ${messages} | 0 |
            | Message Should Contain Field | ${msg['value']} | name |
        """
        if 'value' in message:
            message = message['value']
        
        if field_name not in message:
            raise AssertionError(f"Message does not contain field '{field_name}'")
        
        self.log_both(f"Message contains field '{field_name}'")
    
    def messages_should_have_count(self, messages, expected_count):
        """
        Verify message count
        
        Args:
            messages: List of messages
            expected_count: Expected count
            
        Example:
            | ${messages}= | Consume Messages | employee-events |
            | Messages Should Have Count | ${messages} | 5 |
        """
        actual_count = len(messages)
        expected_count = int(expected_count)
        
        if actual_count != expected_count:
            raise AssertionError(
                f"Expected {expected_count} messages, but got {actual_count}"
            )
        
        self.log_both(f"Message count verified: {expected_count}")
    
    def wait_for_messages(self, topic, expected_count, timeout=30):
        """
        Wait for messages to appear in topic
        
        Args:
            topic: Topic name
            expected_count: Expected number of messages
            timeout: Timeout in seconds (default: 30)
            
        Example:
            | Wait For Messages | employee-events | 5 | 30 |
        """
        start_time = time.time()
        
        while time.time() - start_time < timeout:
            messages = self.consume_messages(topic, timeout_ms=2000, max_messages=expected_count)
            
            if len(messages) >= expected_count:
                self.log_both(f"Found {len(messages)} messages in topic '{topic}'")
                return messages
            
            time.sleep(1)
        
        raise AssertionError(
            f"Timeout waiting for {expected_count} messages in topic '{topic}'"
        )
