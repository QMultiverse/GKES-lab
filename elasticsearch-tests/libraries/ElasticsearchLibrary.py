"""
Elasticsearch Library for Robot Framework
Handles connection, data retrieval, and data ingestion using pandas

Elasticsearch is secured: HTTPS with the lab CA, and the robot-tests user (security/clients.py).
"""

import logging
import os
import sys

import pandas as pd
from elastic_transport import ConnectionError as TransportConnectionError, TlsError
from elasticsearch import AuthenticationException, AuthorizationException, Elasticsearch
from elasticsearch.helpers import bulk
from robot.api import logger
from typing import List, Dict, Any
import json

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from security.clients import CERT_DIR, elasticsearch_options  # noqa: E402

# An index name in the consumer's kafka-messages-* space: robot-tests may read there, never write or delete
CONSUMER_INDEX = 'kafka-messages-security-check'


class ElasticsearchLibrary:
    """Library for Elasticsearch operations with pandas support"""
    
    ROBOT_LIBRARY_SCOPE = 'GLOBAL'
    
    def __init__(self):
        """Initialize the library"""
        self.es_client = None
        self.host = None
        self.port = None
        
    def log_both(self, message):
        """Helper to log to both console and log file"""
        logger.info(message)
        logger.console(message)
    
    def connect_to_elasticsearch(self, host: str = "localhost", port: int = 9200):
        """
        Connect to Elasticsearch cluster
        
        Args:
            host: Elasticsearch host (default: localhost)
            port: Elasticsearch port (default: 9200)
            
        Example:
            | Connect To Elasticsearch | localhost | 9200 |
        """
        self.host = host
        self.port = port
        
        try:
            self.es_client = Elasticsearch(**elasticsearch_options(host, port))
            
            # Verify connection
            if self.es_client.ping():
                self.log_both(f"Successfully connected to Elasticsearch at {host}:{port}")
                
                # Get cluster info
                info = self.es_client.info()
                self.log_both(f"Cluster name: {info['cluster_name']}")
                self.log_both(f"ES version: {info['version']['number']}")
            else:
                raise Exception(f"Failed to ping Elasticsearch at {host}:{port}")
                
        except Exception as e:
            self.log_both(f"ERROR: Failed to connect to Elasticsearch: {str(e)}")
            raise
    
    def elasticsearch_request_should_be_refused(self, request, host='localhost', port=9200):
        """
        Makes one request of the given kind on a separate connection and checks Elasticsearch, or the client's
        certificate check, refuses it. Returns the error. The connection of Connect To Elasticsearch is not used.

        request: plain http | no credentials | wrong password | untrusted server certificate |
                 write to the consumer index | delete the consumer index

        Example:
            | Elasticsearch Request Should Be Refused | no credentials |
        """
        cases = {
            # (connection options, what to do, the error expected)
            'plain http': ({'scheme': 'http', 'credentials': False}, 'info', TransportConnectionError),
            'no credentials': ({'credentials': False}, 'info', AuthenticationException),
            'wrong password': ({'password': 'not-the-password'}, 'info', AuthenticationException),
            'untrusted server certificate': ({'ca_cert': CERT_DIR / 'untrusted' / 'ca.crt'}, 'info', TlsError),
            'write to the consumer index': ({}, 'write', AuthorizationException),
            'delete the consumer index': ({}, 'delete', AuthorizationException),
        }
        if request not in cases:
            raise ValueError(f"Unknown request '{request}': use {', '.join(cases)}")
        options, action, expected = cases[request]
        client = Elasticsearch(**elasticsearch_options(host, port, **options), max_retries=0)
        # The client warns about a failing node: expected here, so not shown as a Robot warning
        node_pool = logging.getLogger('elastic_transport.node_pool')
        level = node_pool.level
        node_pool.setLevel(logging.ERROR)
        try:
            if action == 'info':
                client.info()
            elif action == 'write':
                client.index(index=CONSUMER_INDEX, document={'written_by': 'robot-tests'})
            else:
                # A name that does not exist: allowed would give 404, so 403 shows the permission is missing
                client.indices.delete(index=CONSUMER_INDEX)
        except expected as e:
            status = getattr(e, 'status_code', None) or getattr(getattr(e, 'meta', None), 'status', None)
            summary = f"{type(e).__name__}" + (f" (HTTP {status})" if isinstance(status, int) else "")
            self.log_both(f"Refused as expected ({request}): {summary}")
            logger.info(f"Details: {e}")
            return summary
        except Exception as e:
            raise AssertionError(f"Expected {expected.__name__} for '{request}', got {type(e).__name__}: {e}")
        finally:
            node_pool.setLevel(level)
            client.close()
        raise AssertionError(f"Elasticsearch accepted the request: {request}")

    def disconnect_from_elasticsearch(self):
        """
        Disconnect from Elasticsearch cluster
        
        Example:
            | Disconnect From Elasticsearch |
        """
        if self.es_client:
            self.es_client.close()
            self.log_both("Disconnected from Elasticsearch")
            self.es_client = None
    
    def ingest_data_from_csv(self, csv_file_path: str, index_name: str) -> int:
        """
        Ingest data from CSV file into Elasticsearch using pandas
        
        Args:
            csv_file_path: Path to CSV file
            index_name: Name of the Elasticsearch index
            
        Returns:
            Number of documents ingested
            
        Example:
            | ${count}= | Ingest Data From CSV | data/employees.csv | employee-index |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            # Read CSV using pandas
            df = pd.read_csv(csv_file_path)
            self.log_both(f"Read {len(df)} records from {csv_file_path}")
            
            # Convert DataFrame to list of dictionaries
            records = df.to_dict('records')
            
            # Prepare bulk actions
            actions = []
            for record in records:
                action = {
                    "_index": index_name,
                    "_source": record
                }
                actions.append(action)
            
            # Bulk insert
            success, failed = bulk(self.es_client, actions, raise_on_error=False)
            
            self.log_both(f"Successfully ingested {success} documents into index '{index_name}'")
            
            if failed:
                self.log_both(f"WARNING: {len(failed)} documents failed to ingest")
            
            # Refresh index to make documents searchable immediately
            self.es_client.indices.refresh(index=index_name)
            
            return success
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to ingest data from CSV: {str(e)}")
            raise
    
    def ingest_data_from_dataframe(self, dataframe: pd.DataFrame, index_name: str) -> int:
        """
        Ingest data from pandas DataFrame into Elasticsearch
        
        Args:
            dataframe: Pandas DataFrame containing data
            index_name: Name of the Elasticsearch index
            
        Returns:
            Number of documents ingested
            
        Example:
            | ${df}= | Create Sample DataFrame |
            | ${count}= | Ingest Data From DataFrame | ${df} | test-index |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            self.log_both(f"Ingesting {len(dataframe)} records from DataFrame")
            
            # Convert DataFrame to list of dictionaries
            records = dataframe.to_dict('records')
            
            # Prepare bulk actions
            actions = []
            for record in records:
                action = {
                    "_index": index_name,
                    "_source": record
                }
                actions.append(action)
            
            # Bulk insert
            success, failed = bulk(self.es_client, actions, raise_on_error=False)
            
            self.log_both(f"Successfully ingested {success} documents into index '{index_name}'")
            
            if failed:
                self.log_both(f"WARNING: {len(failed)} documents failed to ingest")
            
            # Refresh index
            self.es_client.indices.refresh(index=index_name)
            
            return success
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to ingest data from DataFrame: {str(e)}")
            raise
    
    def retrieve_all_records(self, index_name: str) -> pd.DataFrame:
        """
        Retrieve all records from an Elasticsearch index as pandas DataFrame
        
        Args:
            index_name: Name of the Elasticsearch index
            
        Returns:
            Pandas DataFrame with all records
            
        Example:
            | ${df}= | Retrieve All Records | employee-index |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            # Query to get all documents
            query = {
                "query": {
                    "match_all": {}
                },
                "size": 10000  # Adjust based on your needs
            }
            
            response = self.es_client.search(index=index_name, body=query)
            hits = response['hits']['hits']
            
            self.log_both(f"Retrieved {len(hits)} records from index '{index_name}'")
            
            # Extract source documents
            records = [hit['_source'] for hit in hits]
            
            # Convert to DataFrame
            df = pd.DataFrame(records)
            
            self.log_both(f"Created DataFrame with shape: {df.shape}")
            
            return df
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to retrieve records: {str(e)}")
            raise
    
    def retrieve_records_with_query(self, index_name: str, query_dict: dict) -> pd.DataFrame:
        """
        Retrieve records from Elasticsearch using a custom query
        
        Args:
            index_name: Name of the Elasticsearch index
            query_dict: Dictionary containing Elasticsearch query DSL
            
        Returns:
            Pandas DataFrame with matching records
            
        Example:
            | ${query}= | Create Dictionary | query | {"match": {"department": "Engineering"}} |
            | ${df}= | Retrieve Records With Query | employee-index | ${query} |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            response = self.es_client.search(index=index_name, body=query_dict)
            hits = response['hits']['hits']
            
            self.log_both(f"Query returned {len(hits)} records from index '{index_name}'")
            
            # Extract source documents
            records = [hit['_source'] for hit in hits]
            
            # Convert to DataFrame
            df = pd.DataFrame(records)
            
            return df
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to retrieve records with query: {str(e)}")
            raise
    
    def get_document_count(self, index_name: str) -> int:
        """
        Get the total count of documents in an index
        
        Args:
            index_name: Name of the Elasticsearch index
            
        Returns:
            Number of documents
            
        Example:
            | ${count}= | Get Document Count | employee-index |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            count = self.es_client.count(index=index_name)['count']
            self.log_both(f"Index '{index_name}' contains {count} documents")
            return count
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to get document count: {str(e)}")
            raise
    
    def delete_index(self, index_name: str):
        """
        Delete an Elasticsearch index
        
        Args:
            index_name: Name of the index to delete
            
        Example:
            | Delete Index | test-index |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            if self.es_client.indices.exists(index=index_name):
                self.es_client.indices.delete(index=index_name)
                self.log_both(f"Deleted index '{index_name}'")
            else:
                self.log_both(f"Index '{index_name}' does not exist")
                
        except Exception as e:
            self.log_both(f"ERROR: Failed to delete index: {str(e)}")
            raise
    
    def index_exists(self, index_name: str) -> bool:
        """
        Check if an index exists
        
        Args:
            index_name: Name of the index
            
        Returns:
            True if index exists, False otherwise
            
        Example:
            | ${exists}= | Index Exists | employee-index |
        """
        if not self.es_client:
            raise Exception("Not connected to Elasticsearch. Call 'Connect To Elasticsearch' first.")
        
        try:
            exists = self.es_client.indices.exists(index=index_name)
            self.log_both(f"Index '{index_name}' exists: {exists}")
            return exists
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to check index existence: {str(e)}")
            raise
    
    def create_sample_dataframe(self) -> pd.DataFrame:
        """
        Create a sample DataFrame for testing purposes
        
        Returns:
            Sample pandas DataFrame
            
        Example:
            | ${df}= | Create Sample DataFrame |
        """
        data = {
            'name': ['John Doe', 'Jane Smith', 'Bob Johnson', 'Alice Williams', 'Charlie Brown'],
            'age': [30, 28, 35, 32, 29],
            'email': ['john@example.com', 'jane@example.com', 'bob@example.com', 
                     'alice@example.com', 'charlie@example.com'],
            'department': ['Engineering', 'Marketing', 'Sales', 'Engineering', 'HR'],
            'salary': [75000, 65000, 70000, 80000, 60000]
        }
        
        df = pd.DataFrame(data)
        self.log_both(f"Created sample DataFrame with {len(df)} records")
        return df
    
    def dataframe_should_contain_rows(self, dataframe: pd.DataFrame, expected_count: int):
        """
        Verify that DataFrame contains expected number of rows
        
        Args:
            dataframe: Pandas DataFrame to check
            expected_count: Expected number of rows
            
        Example:
            | ${df}= | Retrieve All Records | employee-index |
            | DataFrame Should Contain Rows | ${df} | 5 |
        """
        actual_count = len(dataframe)
        
        if actual_count != expected_count:
            raise AssertionError(
                f"DataFrame contains {actual_count} rows, expected {expected_count} rows"
            )
        
        self.log_both(f"DataFrame contains expected {expected_count} rows")
    
    def dataframe_should_contain_column(self, dataframe: pd.DataFrame, column_name: str):
        """
        Verify that DataFrame contains a specific column
        
        Args:
            dataframe: Pandas DataFrame to check
            column_name: Expected column name
            
        Example:
            | ${df}= | Retrieve All Records | employee-index |
            | DataFrame Should Contain Column | ${df} | name |
        """
        if column_name not in dataframe.columns:
            raise AssertionError(
                f"DataFrame does not contain column '{column_name}'. "
                f"Available columns: {list(dataframe.columns)}"
            )
        
        self.log_both(f"DataFrame contains column '{column_name}'")
    
    def get_dataframe_column_values(self, dataframe: pd.DataFrame, column_name: str) -> list:
        """
        Get all values from a specific column in DataFrame
        
        Args:
            dataframe: Pandas DataFrame
            column_name: Name of the column
            
        Returns:
            List of values from the column
            
        Example:
            | ${df}= | Retrieve All Records | employee-index |
            | ${names}= | Get DataFrame Column Values | ${df} | name |
        """
        if column_name not in dataframe.columns:
            raise Exception(f"Column '{column_name}' not found in DataFrame")
        
        values = dataframe[column_name].tolist()
        self.log_both(f"Retrieved {len(values)} values from column '{column_name}'")
        
        return values
