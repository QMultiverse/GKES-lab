"""
Elasticsearch Verification Library for Robot Framework
Used to verify that Kafka messages made it to Elasticsearch via the Java consumer

Elasticsearch is secured: HTTPS with the lab CA, and the robot-tests user (security/clients.py).
"""

import os
import sys

from elasticsearch import Elasticsearch
from robot.api import logger
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from security.clients import elasticsearch_options  # noqa: E402


class ElasticsearchVerificationLibrary:
    """Library for verifying Kafka messages in Elasticsearch"""
    
    ROBOT_LIBRARY_SCOPE = 'GLOBAL'
    
    def __init__(self):
        """Initialize the library"""
        self.es_client = None
        
    def log_both(self, message):
        """Helper to log to both console and log file"""
        logger.info(message)
        logger.console(message)
    
    def connect_to_elasticsearch(self, host='localhost', port=9200):
        """
        Connect to Elasticsearch
        
        Args:
            host: Elasticsearch host
            port: Elasticsearch port
            
        Example:
            | Connect To Elasticsearch | localhost | 9200 |
        """
        try:
            self.es_client = Elasticsearch(**elasticsearch_options(host, port))
            
            if self.es_client.ping():
                info = self.es_client.info()
                self.log_both(f"Connected to Elasticsearch: {info['cluster_name']}")
            else:
                raise Exception(f"Failed to ping Elasticsearch at {host}:{port}")
                
        except Exception as e:
            self.log_both(f"ERROR: {str(e)}")
            raise
    
    def disconnect_from_elasticsearch(self):
        """
        Disconnect from Elasticsearch
        
        Example:
            | Disconnect From Elasticsearch |
        """
        if self.es_client:
            self.es_client.close()
            self.log_both("Disconnected from Elasticsearch")
    
    def search_kafka_messages(self, index_pattern, query=None, size=100):
        """
        Search for Kafka messages in Elasticsearch
        
        Args:
            index_pattern: Index pattern (e.g., kafka-messages-*)
            query: Optional query dict
            size: Number of results to return
            
        Returns:
            List of messages
            
        Example:
            | ${messages}= | Search Kafka Messages | kafka-messages-employee-events-* |
        """
        if not self.es_client:
            raise Exception("Not connected. Call 'Connect To Elasticsearch' first.")
        
        try:
            if not query:
                query = {"query": {"match_all": {}}}
            
            query["size"] = int(size)
            query["sort"] = [{"@timestamp": {"order": "desc"}}]
            
            response = self.es_client.search(index=index_pattern, body=query)
            hits = response['hits']['hits']
            
            self.log_both(f"Found {len(hits)} messages in index '{index_pattern}'")
            
            return [hit['_source'] for hit in hits]
            
        except Exception as e:
            self.log_both(f"ERROR: {str(e)}")
            raise
    
    def wait_for_kafka_messages_in_elasticsearch(
        self, 
        index_pattern, 
        expected_count, 
        timeout=60,
        query=None
    ):
        """
        Wait for Kafka messages to appear in Elasticsearch
        
        Args:
            index_pattern: Index pattern
            expected_count: Expected number of messages
            timeout: Timeout in seconds
            query: Optional query dict
            
        Returns:
            List of messages
            
        Example:
            | ${messages}= | Wait For Kafka Messages In Elasticsearch | 
            | ... | kafka-messages-employee-events-* | 5 | 60 |
        """
        if not self.es_client:
            raise Exception("Not connected. Call 'Connect To Elasticsearch' first.")
        
        # Robot passes plain arguments as strings
        expected_count = int(expected_count)
        timeout = float(timeout)
        start_time = time.time()
        
        while time.time() - start_time < timeout:
            try:
                # Refresh indices first
                self.es_client.indices.refresh(index=index_pattern)
                
                messages = self.search_kafka_messages(
                    index_pattern, 
                    query=query, 
                    size=expected_count
                )
                
                if len(messages) >= expected_count:
                    self.log_both(
                        f"Found {len(messages)} messages in Elasticsearch "
                        f"(expected: {expected_count})"
                    )
                    return messages
                
                self.log_both(
                    f"Found {len(messages)} messages, waiting for {expected_count}..."
                )
                time.sleep(2)
                
            except Exception as e:
                self.log_both(f"Search attempt failed: {str(e)}")
                time.sleep(2)
        
        raise AssertionError(
            f"Timeout waiting for {expected_count} messages in '{index_pattern}'"
        )
    
    def verify_message_field(self, message, field_name, expected_value=None):
        """
        Verify message field exists and optionally check value
        
        Args:
            message: Message dict
            field_name: Field name to check
            expected_value: Optional expected value
            
        Example:
            | ${messages}= | Search Kafka Messages | kafka-messages-* |
            | ${msg}= | Get From List | ${messages} | 0 |
            | Verify Message Field | ${msg} | name | John Doe |
        """
        if field_name not in message:
            raise AssertionError(f"Message does not contain field '{field_name}'")
        
        if expected_value is not None:
            actual_value = message[field_name]
            if actual_value != expected_value:
                raise AssertionError(
                    f"Field '{field_name}' has value '{actual_value}', "
                    f"expected '{expected_value}'"
                )
        
        self.log_both(f"Message field '{field_name}' verified")
    
    def get_message_count_in_index(self, index_pattern):
        """
        Get total count of messages in index
        
        Args:
            index_pattern: Index pattern
            
        Returns:
            Message count
            
        Example:
            | ${count}= | Get Message Count In Index | kafka-messages-* |
        """
        if not self.es_client:
            raise Exception("Not connected. Call 'Connect To Elasticsearch' first.")
        
        try:
            result = self.es_client.count(index=index_pattern)
            count = result['count']
            self.log_both(f"Index '{index_pattern}' contains {count} messages")
            return count
            
        except Exception as e:
            self.log_both(f"ERROR: {str(e)}")
            raise
    
    def delete_kafka_index(self, index_pattern):
        """
        Delete Kafka message indices
        
        Args:
            index_pattern: Index pattern to delete
            
        Example:
            | Delete Kafka Index | kafka-messages-employee-events-* |
        """
        if not self.es_client:
            raise Exception("Not connected. Call 'Connect To Elasticsearch' first.")
        
        try:
            # Elasticsearch 8 refuses wildcard deletes (action.destructive_requires_name), so resolve the names first
            found = self.es_client.options(ignore_status=404).indices.get(index=index_pattern, allow_no_indices=True)
            names = [name for name in found.body if not name.startswith("error")] if found.meta.status == 200 else []
            if names:
                self.es_client.indices.delete(index=",".join(names))
            self.log_both(f"Deleted {len(names)} indices matching '{index_pattern}'")
            
        except Exception as e:
            self.log_both(f"ERROR: {str(e)}")
            raise
    
    def verify_pipeline_metadata(self, message):
        """
        Verify that the pipeline metadata exists
        
        Args:
            message: Message dict
            
        Example:
            | ${messages}= | Search Kafka Messages | kafka-messages-* |
            | ${msg}= | Get From List | ${messages} | 0 |
            | Verify Pipeline Metadata | ${msg} |
        """
        required_fields = ['processed_at', 'pipeline', 'kafka_partition', 'kafka_offset']
        
        missing_fields = [f for f in required_fields if f not in message]
        
        if missing_fields:
            raise AssertionError(
                f"Message missing pipeline metadata fields: {missing_fields}"
            )
        
        self.log_both("Pipeline metadata verified")
    
    def search_by_kafka_topic(self, topic_name, from_date=None):
        """
        Search messages by original Kafka topic
        
        Args:
            topic_name: Kafka topic name
            from_date: Optional from date (YYYY-MM-DD)
            
        Returns:
            List of messages
            
        Example:
            | ${messages}= | Search By Kafka Topic | employee-events | 2026-01-19 |
        """
        if not self.es_client:
            raise Exception("Not connected. Call 'Connect To Elasticsearch' first.")
        
        if from_date:
            index_pattern = f"kafka-messages-{topic_name}-{from_date}*"
        else:
            index_pattern = f"kafka-messages-{topic_name}-*"
        
        return self.search_kafka_messages(index_pattern)
