"""
The run snapshot (observability, docs/design/stage-2-observability.md section 5): what the services did while
the tests ran, asked of Prometheus when the telemetry is built and kept in telemetry.json as
build.service_metrics. Prometheus keeps 30 days; the evidence keeps each build's snapshot for 180.

    window_s           the run's length: from build.started to now
    grpc_calls         gRPC calls handled                          grpc_errors   those not OK (NOT_FOUND included:
    grpc_p95_s         95th percentile of their handling time                    the tests ask for it)
    consumer_records   messages the Java consumer read             consumer_indexed   documents indexed
    dead_letters       messages sent to the dead-letter topic, by reason
    consumer_lag_max   the consumer group's largest lag            bulk_p95_s   95th percentile bulk write time
    end_to_end_p95_s   95th percentile from Kafka timestamp to indexed
    es_status          Elasticsearch's last reported status (green, yellow, red)
    targets_down       lab targets Prometheus knew but never reached during the run
    grpc_by_method     gRPC calls by method and status code, e.g. {"GetEmployee": {"OK": 9, "NOT_FOUND": 2}}
                       (stage 3: which RPCs and codes the tests reach; absent from older snapshots)

A value is null when no service reported it (a gRPC-only run has no consumer figures). The whole snapshot is
null when Prometheus cannot be reached: the observability stack is optional, so that is a note, not a warning.

Counts are exact: the raw samples of the window are added up here (a drop means the process restarted), not
increase(), which extrapolates to the window's edges and would turn 7 calls of a 5-second server into 9. They
rely on each counter's starting 0: Prometheus records it (created-timestamp-zero-ingestion), and the consumer
creates its series at 0 when it starts. The percentiles use histogram_quantile, where extrapolation cancels out.
"""

import json
import math
import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

DEFAULT_URL = "http://127.0.0.1:9090"
LAB_TARGETS = 'job=~"grpc-server|kafka-consumer|kafka-exporter|es-exporter"'
NUMBERS = ("window_s", "grpc_calls", "grpc_errors", "grpc_p95_s", "consumer_records", "consumer_indexed",
           "consumer_lag_max", "bulk_p95_s", "end_to_end_p95_s")
KEYS = NUMBERS + ("dead_letters", "es_status", "targets_down")
OPTIONAL_KEYS = ("grpc_by_method",)
ES_COLOURS = ("green", "yellow", "red")


class Unreachable(Exception):
    """Prometheus did not answer."""


def url():
    return (os.environ.get("PROMETHEUS_URL") or DEFAULT_URL).rstrip("/")


def query(promql, at=None, timeout=5):
    """The result vector of an instant PromQL query: a list of (labels, value)."""
    params = {"query": promql}
    if at is not None:
        params["time"] = f"{at:.3f}"
    request = f"{url()}/api/v1/query?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except (OSError, ValueError) as error:
        raise Unreachable(f"Prometheus at {url()} did not answer ({error})") from error
    if body.get("status") != "success":
        raise Unreachable(f"Prometheus refused the query {promql!r}: {body.get('error')}")
    data = body["data"]
    if data.get("resultType") == "matrix":  # a range selector: each series' raw samples
        return [(r.get("metric", {}), [float(v) for _, v in r["values"]]) for r in data["result"]]
    return [(r.get("metric", {}), float(r["value"][1])) for r in data["result"]]


def counted(series):
    """How much each counter rose over its raw samples; a drop is a restart, which counts from 0 again."""
    total = 0.0
    for _, values in series:
        for before, after in zip(values, values[1:]):
            total += after - before if after >= before else after
    return total


def counted_by(series, label):
    groups = {}
    for labels, values in series:
        groups.setdefault(labels.get(label, "unknown"), []).append((labels, values))
    return {key: counted(rows) for key, rows in groups.items()}


def counted_by_two(series, first, second):
    """{first label value: {second label value: count}}, only counts above 0."""
    nested = {}
    for key, rows in _groups(series, first).items():
        counts = {k: round(v) for k, v in counted_by(rows, second).items() if round(v) > 0}
        if counts:
            nested[key] = counts
    return nested


def _groups(series, label):
    groups = {}
    for labels, values in series:
        groups.setdefault(labels.get(label, "unknown"), []).append((labels, values))
    return groups


def _number(rows, digits=3):
    """The first value, rounded; None when there is none (or it is not a number, e.g. a quantile of nothing)."""
    if not rows or math.isnan(rows[0][1]) or math.isinf(rows[0][1]):
        return None
    value = max(0.0, rows[0][1])
    return round(value) if digits == 0 else round(value, digits)


def window_seconds(started, now=None):
    """Seconds from build.started (ISO 8601) to now, at least 60 (Prometheus needs a few scrapes)."""
    now = now or datetime.now(timezone.utc)
    begun = datetime.fromisoformat(started.replace("Z", "+00:00"))
    return max(60, math.ceil((now - begun).total_seconds()))


def take(started, now=None, ask=query):
    """(service_metrics, note): the snapshot, or (None, why not)."""
    if not started:
        return None, "the run's start is not known"
    now = now or datetime.now(timezone.utc)
    w = window_seconds(started, now)
    at = now.timestamp()
    r = f"[{w}s]"

    def q(promql):
        return ask(promql, at)

    try:
        q("vector(1)")
    except Unreachable as error:
        return None, str(error)
    try:
        colours = {m.get("color"): v for m, v in
                   q(f"max by (color) (last_over_time(elasticsearch_cluster_health_status{r}))")}
        def exact(selector):
            series = q(f"{selector}{r}")
            return round(counted(series)) if series else None

        metrics = {
            "window_s": w,
            "grpc_calls": exact("grpc_server_handled_total"),
            "grpc_errors": exact('grpc_server_handled_total{grpc_code!="OK"}'),
            "grpc_p95_s": _number(q("histogram_quantile(0.95, sum by (le) "
                                    f"(increase(grpc_server_handling_seconds_bucket{r})))"), 4),
            "consumer_records": exact("lab_consumer_records_total"),
            "consumer_indexed": exact("lab_consumer_indexed_total"),
            # only the reasons that happened (the consumer reports every reason, most at 0)
            "dead_letters": {reason: round(n) for reason, n in
                             counted_by(q(f"lab_consumer_dead_letters_total{r}"), "reason").items() if round(n) > 0},
            "consumer_lag_max": _number(q("max(max_over_time(kafka_consumergroup_lag_sum"
                                          f'{{consumergroup="kafka-es-consumer"}}{r}))'), 0),
            "bulk_p95_s": _number(q("histogram_quantile(0.95, sum by (le) "
                                    f"(increase(lab_consumer_bulk_seconds_bucket{r})))"), 4),
            "end_to_end_p95_s": _number(q("histogram_quantile(0.95, sum by (le) "
                                          f"(increase(lab_consumer_end_to_end_seconds_bucket{r})))"), 3),
            "es_status": next((c for c in ES_COLOURS if colours.get(c) == 1), None),
            "targets_down": sorted({m.get("job", "?") for m, _ in
                                    q(f"max by (job) (max_over_time(up{{{LAB_TARGETS}}}{r})) == 0")}),
            "grpc_by_method": counted_by_two(q(f"grpc_server_handled_total{r}"), "grpc_method", "grpc_code"),
        }
    except Unreachable as error:
        return None, str(error)
    return metrics, None


def problems(metrics):
    """Every way a service_metrics object breaks the contract (empty when it meets it, or is null)."""
    if metrics is None:
        return []
    if not isinstance(metrics, dict):
        return ["build: service_metrics is not an object"]
    found = [f"build: service_metrics.{k} is missing" for k in KEYS if k not in metrics]
    found += [f"build: service_metrics.{k} is not a known key" for k in metrics
              if k not in KEYS and k not in OPTIONAL_KEYS]
    by_method = metrics.get("grpc_by_method", {})
    if not (isinstance(by_method, dict) and all(
            isinstance(m, str) and isinstance(codes, dict) and all(
                isinstance(c, str) and isinstance(n, int) and not isinstance(n, bool) and n >= 0
                for c, n in codes.items()) for m, codes in by_method.items())):
        found.append("build: service_metrics.grpc_by_method must map methods to codes to counts")
    for k in NUMBERS:
        v = metrics.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
            found.append(f"build: service_metrics.{k} must be a number, zero or more, or null")
    letters = metrics.get("dead_letters")
    if not (isinstance(letters, dict) and all(isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool)
                                              and v >= 0 for k, v in letters.items())):
        found.append("build: service_metrics.dead_letters must map reasons to counts")
    if metrics.get("es_status") not in (None,) + ES_COLOURS:
        found.append("build: service_metrics.es_status must be green, yellow, red or null")
    down = metrics.get("targets_down")
    if not (isinstance(down, list) and all(isinstance(t, str) for t in down)):
        found.append("build: service_metrics.targets_down must be a list of job names")
    return found


def describe(metrics):
    """One line for the build log."""
    def show(v, unit=""):
        return "-" if v is None else f"{v}{unit}"
    letters = sum(metrics["dead_letters"].values())
    return (f"{show(metrics['grpc_calls'])} gRPC calls ({show(metrics['grpc_errors'])} not OK, p95 "
            f"{show(metrics['grpc_p95_s'], ' s')}), {show(metrics['consumer_indexed'])} indexed, {letters} dead "
            f"letters, lag max {show(metrics['consumer_lag_max'])}, Kafka to indexed p95 "
            f"{show(metrics['end_to_end_p95_s'], ' s')}, Elasticsearch {show(metrics['es_status'])}"
            + (f", never reached: {', '.join(metrics['targets_down'])}" if metrics["targets_down"] else ""))
