"""
Prometheus metrics for the gRPC employee service (observability, docs/design/stage-2-observability.md).

A server interceptor measures every call of every method, with the names most gRPC services use:

    grpc_server_started_total       calls started                              grpc_service, grpc_method
    grpc_server_handled_total       calls finished, by status code             ... grpc_code (OK, NOT_FOUND, ...)
    grpc_server_handling_seconds    how long calls took (histogram)            grpc_service, grpc_method
    grpc_server_msg_sent_total      messages sent (StreamEmployees: one each)  grpc_service, grpc_method
    lab_grpc_in_flight_requests     calls being handled right now              grpc_service, grpc_method
    lab_grpc_events_published_total the employee events sent to Kafka          event_type, outcome

They are served on http://127.0.0.1:9464/metrics (GRPC_METRICS_PORT; 0 turns them off): this PC only, where the
observability stack's Prometheus reaches it through host.docker.internal. No employee data is ever a label.
"""

import logging
import os
import socket
import time

import grpc
from prometheus_client import Counter, Gauge, Histogram, start_http_server

log = logging.getLogger("employee-server.metrics")

DEFAULT_PORT = 9464
LABELS = ("grpc_service", "grpc_method")
STARTED = Counter("grpc_server_started_total", "gRPC calls started", LABELS)
HANDLED = Counter("grpc_server_handled_total", "gRPC calls finished, by status code", LABELS + ("grpc_code",))
HANDLING = Histogram("grpc_server_handling_seconds", "How long gRPC calls took", LABELS,
                     buckets=(0.0005, 0.001, 0.0025, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5))
SENT = Counter("grpc_server_msg_sent_total", "gRPC messages sent", LABELS)
IN_FLIGHT = Gauge("lab_grpc_in_flight_requests", "gRPC calls being handled right now", LABELS)
EVENTS = Counter("lab_grpc_events_published_total", "Employee events sent to Kafka, by outcome",
                 ("event_type", "outcome"))


def _names(full_method):
    """'/employee.EmployeeService/GetEmployee' -> ('employee.EmployeeService', 'GetEmployee')."""
    service, _, method = full_method.lstrip("/").rpartition("/")
    return service or "unknown", method or full_method


def _code(context, failed):
    """The call's status code: the one the method set (e.g. NOT_FOUND), else OK, or UNKNOWN if it raised."""
    code = context.code() if hasattr(context, "code") else None
    if isinstance(code, grpc.StatusCode):
        return code.name
    return "UNKNOWN" if failed else "OK"


class _Call:
    """Measures one call: started, in flight, and on exit its duration and status code."""

    def __init__(self, labels, context):
        self.labels, self.context = labels, context

    def __enter__(self):
        STARTED.labels(*self.labels).inc()
        IN_FLIGHT.labels(*self.labels).inc()
        self.start = time.perf_counter()
        return self

    def __exit__(self, error_type, error, traceback):
        HANDLING.labels(*self.labels).observe(time.perf_counter() - self.start)
        IN_FLIGHT.labels(*self.labels).dec()
        HANDLED.labels(*self.labels, _code(self.context, error_type is not None)).inc()
        return False


class MetricsInterceptor(grpc.ServerInterceptor):
    """Wraps every method's handler so each call is counted and timed; the methods themselves are unchanged."""

    def intercept_service(self, continuation, handler_call_details):
        handler = continuation(handler_call_details)
        if handler is None:
            return None
        labels = _names(handler_call_details.method)
        if handler.unary_unary:
            behavior = handler.unary_unary

            def unary_unary(request, context):
                with _Call(labels, context):
                    response = behavior(request, context)
                SENT.labels(*labels).inc()
                return response

            return grpc.unary_unary_rpc_method_handler(unary_unary, handler.request_deserializer,
                                                       handler.response_serializer)
        if handler.unary_stream:
            behavior = handler.unary_stream

            def unary_stream(request, context):
                with _Call(labels, context):
                    for response in behavior(request, context):
                        SENT.labels(*labels).inc()
                        yield response

            return grpc.unary_stream_rpc_method_handler(unary_stream, handler.request_deserializer,
                                                        handler.response_serializer)
        return handler  # client streaming: not used by this service, served unmeasured


def event_published(event_type, outcome):
    """Counts an employee event: outcome published, failed (Kafka refused or unreachable) or disabled (no Kafka)."""
    EVENTS.labels(event_type, outcome).inc()


def start_endpoint(port=None):
    """Serves the metrics on 127.0.0.1. Returns the port, or None when turned off or the port is taken (the
    service runs on without metrics: they must never stop it)."""
    port = int(os.environ.get("GRPC_METRICS_PORT", DEFAULT_PORT) if port is None else port)
    if port == 0:
        log.info("Metrics turned off (GRPC_METRICS_PORT=0)")
        return None
    # The web server binds with address reuse, which on Windows lets a second one share a taken port silently:
    # so first check nothing answers there already (e.g. another gRPC server's metrics)
    with socket.socket() as probe:
        probe.settimeout(0.5)
        if probe.connect_ex(("127.0.0.1", port)) == 0:
            log.warning("Metrics not served: something already listens on 127.0.0.1:%s", port)
            return None
    try:
        start_http_server(port, addr="127.0.0.1")
    except OSError as error:
        log.warning("Metrics not served: port %s on 127.0.0.1 is not free (%s)", port, error)
        return None
    log.info("Metrics on http://127.0.0.1:%s/metrics", port)
    return port
