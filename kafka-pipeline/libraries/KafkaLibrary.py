"""
Kafka Library for Robot Framework
Provides keywords for Kafka producer and consumer operations

Messages are sent and read through the Java Kafka test client (java_kafka_client.py, which runs
lab.client.KafkaTestClient from the consumer's jar), so the tests talk to Kafka through Java. It signs every
message with the consumer's own HMAC code, or breaks the signature on purpose for the dead-letter tests.
Topic administration (list, create, describe) and the negative security tests (refused connections, denied
operations) use the Python Kafka client: they need deliberately misconfigured clients.

Kafka is secured (security/clients.py): TLS with the robot-tests client certificate and permissions per
certificate. Messages with a missing or wrong signature go to the dead-letter topic instead of Elasticsearch.
"""

import os
import sys

from kafka import KafkaProducer, KafkaConsumer, KafkaAdminClient, TopicPartition
from kafka.admin import NewTopic
from kafka.errors import KafkaConfigurationError, KafkaError
from robot.api import logger
import json
import time
from typing import List, Dict, Any

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from security.clients import CERT_DIR, kafka_options, sign_message  # noqa: E402
from java_kafka_client import JavaKafkaClient  # noqa: E402

DEAD_LETTER_TOPIC = 'pipeline-dead-letter'

# The connections the broker must refuse (keyword "Kafka Connection Should Be Refused"): kafka_options for each
REFUSED_CONNECTIONS = {
    'plain text': {'tls': False},
    'no client certificate': {'client': None},
    'untrusted client certificate': {'cert_dir': CERT_DIR / 'untrusted'},
}

# What the permissions must deny (keyword "Kafka Operation Should Be Denied"): (certificate, action, topic)
DENIED_OPERATIONS = {
    'consumer certificate writes': ('kafka-consumer', 'write', 'employee-events'),
    'grpc service certificate reads': ('grpc-service', 'read', 'grpc-employee-events'),
    'tests write the grpc service topic': ('robot-tests', 'write', 'grpc-employee-events'),
}


def _text(value):
    """A message value as sent: dicts and lists as JSON, bytes as UTF-8 text."""
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode('utf-8')
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _json_or_text(value):
    """A message value as read: the JSON it holds, or the text when it is not JSON."""
    try:
        return json.loads(value) if value is not None else None
    except ValueError:
        return value


class KafkaLibrary:
    """Library for Apache Kafka operations"""
    
    ROBOT_LIBRARY_SCOPE = 'GLOBAL'
    
    def __init__(self):
        """Initialize the library"""
        self.java = None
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
                client_id='robot-framework-admin',
                **kafka_options()
            )

            # Messages go through the Java test client (it starts a short-lived JVM per call)
            self.java = JavaKafkaClient(bootstrap_servers)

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
        self.java = None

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
        self._require_connection()

        try:
            sent = self.java.produce([{'topic': topic, 'key': key, 'value': _text(message)}])[0]

            self.log_both(
                f"Produced message to topic '{topic}' via the Java client "
                f"[partition: {sent['partition']}, offset: {sent['offset']}]"
            )

            return sent
            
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
        self._require_connection()

        try:
            # One call to the Java client for all of them
            sent = self.java.produce([{'topic': topic, 'value': _text(message)} for message in messages])
            count = len(sent)
            self.log_both(f"Produced {count} messages to topic '{topic}' via the Java client")

            return count
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to produce messages: {str(e)}")
            raise
    
    def consume_messages(self, topic, timeout_ms=5000, max_messages=10, test_id=None):
        """
        Consume messages from Kafka topic (through the Java client), from the beginning of the topic

        Args:
            topic: Topic name
            timeout_ms: Timeout in milliseconds (default: 5000)
            max_messages: Maximum number of messages to consume (default: 10)
            test_id: Only this test's messages (their test_id field); default: any message

        Returns:
            List of consumed messages: topic, partition, offset, key, value (the JSON it holds), headers

        Example:
            | ${messages}= | Consume Messages | employee-events | 10000 | 5 |
        """
        self._require_connection()

        try:
            records = self.java.read(topic, test_id=test_id, count=max_messages, timeout_ms=timeout_ms)
            messages = [dict(record, value=_json_or_text(record['value'])) for record in records]
            self.log_both(f"Consumed {len(messages)} messages from topic '{topic}' via the Java client")

            return messages
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to consume messages: {str(e)}")
            raise
    
    def produce_message_with_signature_problem(self, topic, message, problem):
        """
        Produces a message whose signature the Java consumer must reject (through the Java client):
        tampered (signed, then changed) | unsigned | wrong secret (signed with another secret) | expired (signed
        10 minutes ago, a replay). The consumer sends it to the dead-letter topic instead of Elasticsearch.

        Example:
            | Produce Message With Signature Problem | employee-events | ${message} | tampered |
        """
        self._require_connection()
        if problem not in ('tampered', 'unsigned', 'wrong secret', 'expired'):
            raise ValueError(f"Unknown problem '{problem}': use tampered, unsigned, wrong secret or expired")
        sent = self.java.produce([{'topic': topic, 'value': _text(message), 'problem': problem}])[0]
        self.log_both(f"Produced a message with a signature problem ({problem}) to '{topic}' via the Java client "
                      f"[partition: {sent['partition']}, offset: {sent['offset']}]")

    def wait_for_dead_letter_message(self, test_id, timeout=60):
        """
        Waits until the dead-letter topic holds the message with this test_id, and returns it:
        {'value': the original message, 'reason': why it was rejected, 'original_topic': where it was sent}.

        Example:
            | ${dead}= | Wait For Dead Letter Message | ${TEST_ID} |
            | Should Be Equal | ${dead}[reason] | bad-signature |
        """
        self._require_connection()
        # One call to the Java client: it reads the dead-letter topic until the message is there or time is up
        records = self.java.read(DEAD_LETTER_TOPIC, test_id=test_id, count=1, timeout_ms=float(timeout) * 1000)
        if not records:
            raise AssertionError(f"No message with test_id {test_id} in {DEAD_LETTER_TOPIC} after {timeout} s")
        record = records[0]
        headers = record['headers']
        found = {'value': _json_or_text(record['value']), 'reason': headers.get('x-dlq-reason'),
                 'original_topic': headers.get('x-original-topic')}
        self.log_both(f"Dead-letter message for {test_id}: reason {found['reason']}, "
                      f"from {found['original_topic']} (read via the Java client)")
        return found

    def _require_connection(self):
        if not self.java:
            raise Exception("Not connected to Kafka. Call 'Connect To Kafka' first.")

    def kafka_connection_should_be_refused(self, connection, bootstrap_servers='localhost:9092'):
        """
        Opens a separate connection of the given kind and checks the broker refuses it.

        connection: plain text | no client certificate | untrusted client certificate

        Example:
            | Kafka Connection Should Be Refused | no client certificate |
        """
        if connection not in REFUSED_CONNECTIONS:
            raise ValueError(f"Unknown connection '{connection}': use {', '.join(REFUSED_CONNECTIONS)}")
        options = kafka_options(**REFUSED_CONNECTIONS[connection])  # a missing certificate file fails here, loudly
        try:
            admin = KafkaAdminClient(bootstrap_servers=bootstrap_servers, request_timeout_ms=5000,
                                     bootstrap_timeout_ms=5000, **options)
        except KafkaConfigurationError:
            raise  # a mistake in the client's settings, not a refusal: must not pass as one
        except Exception as e:  # the broker would not talk to it: kafka-python says "Unable to bootstrap"
            self.log_both(f"Refused as expected ({connection}): {type(e).__name__}: {e}")
            return type(e).__name__
        try:
            topics = admin.list_topics()
        except Exception as e:
            self.log_both(f"Refused as expected ({connection}): {type(e).__name__}")
            return type(e).__name__
        finally:
            admin.close()
        raise AssertionError(f"The broker accepted a connection with {connection} ({len(topics)} topics listed)")

    def kafka_operation_should_be_denied(self, operation, bootstrap_servers='localhost:9092'):
        """
        Tries what a certificate is not allowed to do and checks Kafka's permissions deny it.

        operation: consumer certificate writes | grpc service certificate reads | tests write the grpc service topic

        Example:
            | Kafka Operation Should Be Denied | consumer certificate writes |
        """
        if operation not in DENIED_OPERATIONS:
            raise ValueError(f"Unknown operation '{operation}': use {', '.join(DENIED_OPERATIONS)}")
        client, action, topic = DENIED_OPERATIONS[operation]
        options = kafka_options(client)
        try:
            if action == 'write':
                producer = KafkaProducer(bootstrap_servers=bootstrap_servers, max_block_ms=10000, retries=0, **options)
                try:
                    value = b'{"written_by": "a certificate without the right"}'
                    producer.send(topic, value=value, headers=sign_message(topic, None, value)).get(timeout=10)
                finally:
                    producer.close(timeout=5)
            else:
                consumer = KafkaConsumer(bootstrap_servers=bootstrap_servers, group_id=None,
                                         consumer_timeout_ms=5000, **options)
                try:
                    partition = TopicPartition(topic, 0)
                    consumer.assign([partition])
                    consumer.seek_to_beginning(partition)
                    consumer.poll(timeout_ms=5000, max_records=1)
                    consumer.poll(timeout_ms=5000, max_records=1)
                finally:
                    consumer.close()
        except KafkaError as e:
            if 'Authorization' not in type(e).__name__:
                raise AssertionError(f"Expected an authorization error for '{operation}', got {type(e).__name__}: {e}")
            self.log_both(f"Denied as expected ({operation}): {type(e).__name__}")
            return type(e).__name__
        raise AssertionError(f"Kafka allowed it: {operation} ({client} {action} {topic})")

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
        # One read through the Java client, which keeps reading until it has them or the time is up
        messages = self.consume_messages(topic, timeout_ms=float(timeout) * 1000, max_messages=expected_count)
        if len(messages) >= int(expected_count):
            self.log_both(f"Found {len(messages)} messages in topic '{topic}'")
            return messages

        raise AssertionError(
            f"Timeout waiting for {expected_count} messages in topic '{topic}'"
        )
