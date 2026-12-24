"""
Optional link from the gRPC employee service to Kafka.

When KAFKA_BOOTSTRAP_SERVERS is set (for example localhost:9092), every create, update and delete is
published as a JSON event to the topic in KAFKA_EMPLOYEE_TOPIC (default grpc-employee-events).
The Java consumer (kafka-pipeline/consumer-java) then writes it to Elasticsearch, index kafka-messages-grpc-employee-events-<date>.

When the variable is not set, or Kafka cannot be reached, the service runs on its own exactly as before:
publishing is a side effect and never makes a gRPC call fail.
"""

import json
import logging
import os
import socket
from datetime import datetime, timezone

log = logging.getLogger("employee-server.kafka")

DEFAULT_TOPIC = "grpc-employee-events"


class NullPublisher:
    """Used when Kafka is not configured: does nothing."""

    enabled = False

    def publish(self, event_type, employee):
        pass

    def close(self):
        pass


class KafkaEventPublisher:
    """Publishes employee events to Kafka."""

    enabled = True

    def __init__(self, bootstrap_servers, topic=DEFAULT_TOPIC):
        from kafka import KafkaProducer  # imported here so the service runs without kafka-python

        self.topic = topic
        self.producer = KafkaProducer(
            bootstrap_servers=bootstrap_servers,
            value_serializer=lambda v: json.dumps(v).encode("utf-8"),
            key_serializer=lambda k: str(k).encode("utf-8"),
            acks="all",
            max_block_ms=5000,  # if Kafka goes away, give up after 5 s instead of the default 60 s
        )

    def publish(self, event_type, employee):
        event = {
            "event_type": event_type,
            "source": "grpc-employee-service",
            "published_at": datetime.now(timezone.utc).isoformat(),
            **employee,
        }
        try:
            self.producer.send(self.topic, key=employee.get("id"), value=event).get(timeout=10)
            log.info("Published %s for employee %s to %s", event_type, employee.get("id"), self.topic)
        except Exception as exc:  # Kafka down must not break the gRPC call
            log.warning("Could not publish %s to Kafka: %s", event_type, exc)

    def close(self):
        self.producer.close(timeout=5)


def _reachable(servers, timeout=2.0):
    """Quick TCP check of the first bootstrap server; kafka-python itself takes ~30 s to give up."""
    host, _, port = servers.split(",")[0].strip().rpartition(":")
    try:
        with socket.create_connection((host or "localhost", int(port or 9092)), timeout=timeout):
            return True
    except (OSError, ValueError):
        return False


def create_publisher():
    """Returns a Kafka publisher if KAFKA_BOOTSTRAP_SERVERS is set and reachable, otherwise a NullPublisher."""
    servers = os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "").strip()
    if not servers:
        log.info("KAFKA_BOOTSTRAP_SERVERS not set: running without Kafka")
        return NullPublisher()
    topic = os.environ.get("KAFKA_EMPLOYEE_TOPIC", DEFAULT_TOPIC)
    if not _reachable(servers):
        log.warning("Kafka at %s not reachable: running without Kafka", servers)
        return NullPublisher()
    try:
        publisher = KafkaEventPublisher(servers, topic)
    except Exception as exc:
        log.warning("Kafka at %s not reachable (%s): running without Kafka", servers, exc)
        return NullPublisher()
    log.info("Publishing employee events to Kafka %s, topic %s", servers, topic)
    return publisher
