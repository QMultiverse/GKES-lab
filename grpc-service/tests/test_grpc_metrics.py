"""
Tests for the gRPC service's Prometheus metrics: a real server with the interceptor, on a free local port
(plain text here, only inside the test), called through a real channel.

    .venv\\Scripts\\python.exe -m unittest discover -s grpc-service\\tests
"""

import os
import sys
import unittest
import urllib.request
from pathlib import Path
from concurrent import futures
from unittest import mock

import grpc
from prometheus_client import REGISTRY

SERVER = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER))
sys.path.insert(0, str(SERVER.parent / "generated"))

import employee_pb2  # noqa: E402
import employee_pb2_grpc  # noqa: E402
import grpc_metrics  # noqa: E402
from employee_server import EmployeeServicer  # noqa: E402
from kafka_publisher import NullPublisher  # noqa: E402

SERVICE = "employee.EmployeeService"


def value(name, **labels):
    return REGISTRY.get_sample_value(name, labels) or 0.0


class GrpcMetricsTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.server = grpc.server(futures.ThreadPoolExecutor(max_workers=4),
                                 interceptors=[grpc_metrics.MetricsInterceptor()])
        employee_pb2_grpc.add_EmployeeServiceServicer_to_server(EmployeeServicer(NullPublisher()), cls.server)
        port = cls.server.add_insecure_port("127.0.0.1:0")
        cls.server.start()
        cls.channel = grpc.insecure_channel(f"127.0.0.1:{port}")
        cls.stub = employee_pb2_grpc.EmployeeServiceStub(cls.channel)

    @classmethod
    def tearDownClass(cls):
        cls.channel.close()
        cls.server.stop(0)

    def test_a_call_is_started_handled_timed_and_its_reply_counted(self):
        labels = {"grpc_service": SERVICE, "grpc_method": "GetEmployee"}
        before = (value("grpc_server_started_total", **labels),
                  value("grpc_server_handled_total", **labels, grpc_code="OK"),
                  value("grpc_server_handling_seconds_count", **labels),
                  value("grpc_server_msg_sent_total", **labels))
        self.assertEqual(self.stub.GetEmployee(employee_pb2.EmployeeRequest(id=1)).name, "John Doe")
        after = (value("grpc_server_started_total", **labels),
                 value("grpc_server_handled_total", **labels, grpc_code="OK"),
                 value("grpc_server_handling_seconds_count", **labels),
                 value("grpc_server_msg_sent_total", **labels))
        self.assertEqual([a - b for a, b in zip(after, before)], [1, 1, 1, 1])
        self.assertEqual(value("lab_grpc_in_flight_requests", **labels), 0)

    def test_the_status_code_the_method_sets_is_recorded(self):
        labels = {"grpc_service": SERVICE, "grpc_method": "GetEmployee", "grpc_code": "NOT_FOUND"}
        before = value("grpc_server_handled_total", **labels)
        with self.assertRaises(grpc.RpcError) as caught:
            self.stub.GetEmployee(employee_pb2.EmployeeRequest(id=999))
        self.assertEqual(caught.exception.code(), grpc.StatusCode.NOT_FOUND)
        self.assertEqual(value("grpc_server_handled_total", **labels) - before, 1)

    def test_a_stream_counts_each_message_it_sends(self):
        labels = {"grpc_service": SERVICE, "grpc_method": "StreamEmployees"}
        before = value("grpc_server_msg_sent_total", **labels)
        sent = list(self.stub.StreamEmployees(employee_pb2.EmptyRequest()))
        self.assertEqual(value("grpc_server_msg_sent_total", **labels) - before, len(sent))
        self.assertEqual(value("grpc_server_handled_total", **labels, grpc_code="OK") >= 1, True)

    def test_events_are_counted_by_outcome(self):
        before = value("lab_grpc_events_published_total", event_type="employee_created", outcome="disabled")
        self.stub.CreateEmployee(employee_pb2.CreateEmployeeRequest(name="M", email="m@x", department="QA",
                                                                    age=30, salary=1.0))
        self.assertEqual(value("lab_grpc_events_published_total", event_type="employee_created",
                               outcome="disabled") - before, 1)

    def test_names_split_service_and_method(self):
        self.assertEqual(grpc_metrics._names("/employee.EmployeeService/GetEmployee"), (SERVICE, "GetEmployee"))

    def test_the_endpoint_serves_on_localhost_or_stays_off(self):
        with mock.patch.dict(os.environ, {"GRPC_METRICS_PORT": "0"}):
            self.assertIsNone(grpc_metrics.start_endpoint())
        with socket_free_port() as free:
            self.assertEqual(grpc_metrics.start_endpoint(free), free)
            body = urllib.request.urlopen(f"http://127.0.0.1:{free}/metrics", timeout=5).read().decode()
            self.assertIn("grpc_server_handled_total", body)
            self.assertIsNone(grpc_metrics.start_endpoint(free))  # taken now: the service runs on without


class socket_free_port:
    """A port nobody listens on, found by binding to port 0 and releasing it."""

    def __enter__(self):
        import socket
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            return s.getsockname()[1]

    def __exit__(self, *args):
        return False


if __name__ == "__main__":
    unittest.main()
