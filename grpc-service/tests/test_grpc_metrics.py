"""
Tests for the gRPC service's Prometheus metrics: a real server with the interceptor, on a free local port
(plain text here, only inside the test), called through a real channel.

    .venv\\Scripts\\python.exe -m unittest discover -s grpc-service\\tests
"""

import urllib.request
from pathlib import Path
from concurrent import futures

import grpc
from prometheus_client import REGISTRY

import pytest

import employee_pb2
import employee_pb2_grpc
import grpc_metrics
from employee_server import EmployeeServicer
from kafka_publisher import NullPublisher

SERVICE = "employee.EmployeeService"


def value(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


@pytest.fixture(scope="module")
def stub():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4),
                             interceptors=[grpc_metrics.MetricsInterceptor()])
    employee_pb2_grpc.add_EmployeeServiceServicer_to_server(EmployeeServicer(NullPublisher()), server)
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    channel = grpc.insecure_channel(f"127.0.0.1:{port}")
    yield employee_pb2_grpc.EmployeeServiceStub(channel)
    channel.close()
    server.stop(0)

def test_a_call_is_started_handled_timed_and_its_reply_counted(stub):
    labels = {"grpc_service": SERVICE, "grpc_method": "GetEmployee"}
    before = (value("grpc_server_started_total", **labels),
              value("grpc_server_handled_total", **labels, grpc_code="OK"),
              value("grpc_server_handling_seconds_count", **labels),
              value("grpc_server_msg_sent_total", **labels))
    assert stub.GetEmployee(employee_pb2.EmployeeRequest(id=1)).name == "John Doe"
    after = (value("grpc_server_started_total", **labels),
             value("grpc_server_handled_total", **labels, grpc_code="OK"),
             value("grpc_server_handling_seconds_count", **labels),
             value("grpc_server_msg_sent_total", **labels))
    assert [a - b for a, b in zip(after, before)] == [1, 1, 1, 1]
    assert value("lab_grpc_in_flight_requests", **labels) == 0

def test_the_status_code_the_method_sets_is_recorded(stub):
    labels = {"grpc_service": SERVICE, "grpc_method": "GetEmployee", "grpc_code": "NOT_FOUND"}
    before = value("grpc_server_handled_total", **labels)
    with pytest.raises(grpc.RpcError) as caught:
        stub.GetEmployee(employee_pb2.EmployeeRequest(id=999))
    assert caught.value.code() == grpc.StatusCode.NOT_FOUND
    assert value("grpc_server_handled_total", **labels) - before == 1

def test_a_stream_counts_each_message_it_sends(stub):
    labels = {"grpc_service": SERVICE, "grpc_method": "StreamEmployees"}
    before = value("grpc_server_msg_sent_total", **labels)
    sent = list(stub.StreamEmployees(employee_pb2.EmptyRequest()))
    assert value("grpc_server_msg_sent_total", **labels) - before == len(sent)
    assert value("grpc_server_handled_total", **labels, grpc_code="OK") >= 1

def test_events_are_counted_by_outcome(stub):
    before = value("lab_grpc_events_published_total", event_type="employee_created", outcome="disabled")
    stub.CreateEmployee(employee_pb2.CreateEmployeeRequest(name="M", email="m@x", department="QA",
                                                                age=30, salary=1.0))
    assert value("lab_grpc_events_published_total", event_type="employee_created",
                           outcome="disabled") - before == 1

def test_names_split_service_and_method():
    assert grpc_metrics._names("/employee.EmployeeService/GetEmployee") == (SERVICE, "GetEmployee")

def test_the_endpoint_serves_on_localhost_or_stays_off(monkeypatch):
    monkeypatch.setenv("GRPC_METRICS_PORT", "0")
    assert grpc_metrics.start_endpoint() is None
    with socket_free_port() as free:
        assert grpc_metrics.start_endpoint(free) == free
        body = urllib.request.urlopen(f"http://127.0.0.1:{free}/metrics", timeout=5).read().decode()
        assert "grpc_server_handled_total" in body
        assert grpc_metrics.start_endpoint(free) is None  # taken now: the service runs on without


class socket_free_port:
    """A port nobody listens on, found by binding to port 0 and releasing it."""

    def __enter__(self):
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def __exit__(self, *args):
        return False


