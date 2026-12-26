"""
Optional link from the gRPC employee service to Kafka.

When KAFKA_BOOTSTRAP_SERVERS is set (for example localhost:9092), every create, update and delete is
published as a JSON event to the topic in KAFKA_EMPLOYEE_TOPIC (default grpc-employee-events).
The Java consumer (kafka-pipeline/consumer-java) then writes it to Elasticsearch, index kafka-messages-grpc-employee-events-<date>.

When the variable is not set, or Kafka cannot be reached, the service runs on its own exactly as before:
publishing is a side effect and never makes a gRPC call fail.

Kafka is secured: the service connects with TLS and its own client certificate (certs/grpc-service.crt), which
may only write this topic, and signs every event (HMAC-SHA256 headers) so the Java consumer accepts it. Both
come from security/clients.py; the signing secret from KAFKA_HMAC_SECRET or the lab secrets file.
"""

import json
import logging
import os
import socket
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from security.clients import hmac_secret, kafka_options, sign_message  # noqa: E402
from grpc_metrics import event_published  # noqa: E402

log = logging.getLogger("employee-server.kafka")

DEFAULT_TOPIC = "grpc-employee-events"


class NullPublisher:
    """Used when Kafka is not configured: does nothing."""

    enabled = False

    def publish(self, event_type, employee):
        event_published(event_type, "disabled")

    def close(self):
        pass


class KafkaEventPublisher:
    """Publishes employee events to Kafka."""

    enabled = True

    def __init__(self, bootstrap_servers, topic=DEFAULT_TOPIC):
        from kafka import KafkaProducer  # imported here so the service runs without kafka-python

        self.topic = topic
        self.secret = hmac_secret()  # fails now, at start-up, rather than on every event
        # No serializers: the event is turned into bytes here, because the signature covers exactly the bytes sent
        self.producer = KafkaProducer(
            bootstrap_servers=bootstrap_servers,
            acks="all",
            max_block_ms=5000,  # if Kafka goes away, give up after 5 s instead of the default 60 s
            **kafka_options("grpc-service"),
        )

    def publish(self, event_type, employee):
        event = {
            "event_type": event_type,
            "source": "grpc-employee-service",
            "published_at": datetime.now(timezone.utc).isoformat(),
            **employee,
        }
        key = str(employee.get("id")).encode("utf-8")
        value = json.dumps(event).encode("utf-8")
        try:
            self.producer.send(self.topic, key=key, value=value,
                               headers=sign_message(self.topic, key, value, self.secret)).get(timeout=10)
            log.info("Published %s for employee %s to %s", event_type, employee.get("id"), self.topic)
            event_published(event_type, "published")
        except Exception as exc:  # Kafka down must not break the gRPC call
            log.warning("Could not publish %s to Kafka: %s", event_type, exc)
            event_published(event_type, "failed")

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
