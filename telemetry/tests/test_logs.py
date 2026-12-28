"""
Tests for the services' log templates (telemetry schema 2, optional build.log_templates).

    .venv\\Scripts\\python.exe -m pytest telemetry\\tests\\test_logs.py
"""

from telemetry import logs

LINES = [
    "2026-12-26 10:00:01 INFO Published employee_created for employee 6 to grpc-employee-events",
    "2026-12-26 10:00:02 INFO Published employee_created for employee 7 to grpc-employee-events",
    "2026-12-26 10:00:03 INFO Published employee_created for employee 8 to grpc-employee-events",
    "2026-12-26 10:00:04 WARN Could not publish employee_updated to Kafka: timed out after 5000 ms",
]


def test_masking():
    assert (logs.mask("2026-12-26T10:00:01.123Z id 42 from 10.0.0.5:9092 key 0xff") ==
                     "<TIME> id <NUM> from <IP> key <HEX>")


def test_lines_become_templates_with_counts():
    found = logs.templates(LINES)
    assert list(found.values()) == [3, 1]
    top = next(iter(found))
    assert "Published employee_created for employee <NUM>" in top
    assert "6" not in top


def test_summarize_a_folder(tmp_path):
    assert logs.summarize(tmp_path / "missing") is None
    (tmp_path / "grpc-server.log").write_text("\n".join(LINES), encoding="utf-8")
    summary = logs.summarize(tmp_path)
    assert list(summary) == ["grpc-server"]
    assert logs.problems(summary) == []


def test_contract():
    assert logs.problems(None) == []
    assert logs.problems({"grpc-server": {"x": -1}})
    assert logs.problems(["x"])


