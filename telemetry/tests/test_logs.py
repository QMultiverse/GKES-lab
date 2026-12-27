"""
Tests for the services' log templates (telemetry schema 2, optional build.log_templates).

    .venv\\Scripts\\python.exe -m unittest discover -s telemetry\\tests -t .
"""

import tempfile
import unittest
from pathlib import Path

from telemetry import logs

LINES = [
    "2026-12-26 10:00:01 INFO Published employee_created for employee 6 to grpc-employee-events",
    "2026-12-26 10:00:02 INFO Published employee_created for employee 7 to grpc-employee-events",
    "2026-12-26 10:00:03 INFO Published employee_created for employee 8 to grpc-employee-events",
    "2026-12-26 10:00:04 WARN Could not publish employee_updated to Kafka: timed out after 5000 ms",
]


class LogsTest(unittest.TestCase):
    def test_masking(self):
        self.assertEqual(logs.mask("2026-12-26T10:00:01.123Z id 42 from 10.0.0.5:9092 key 0xff"),
                         "<TIME> id <NUM> from <IP> key <HEX>")

    def test_lines_become_templates_with_counts(self):
        found = logs.templates(LINES)
        self.assertEqual(list(found.values()), [3, 1])
        top = next(iter(found))
        self.assertIn("Published employee_created for employee <NUM>", top)
        self.assertNotIn("6", top)

    def test_summarize_a_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(logs.summarize(Path(folder) / "missing"))
            (Path(folder) / "grpc-server.log").write_text("\n".join(LINES), encoding="utf-8")
            summary = logs.summarize(folder)
        self.assertEqual(list(summary), ["grpc-server"])
        self.assertEqual(logs.problems(summary), [])

    def test_contract(self):
        self.assertEqual(logs.problems(None), [])
        self.assertTrue(logs.problems({"grpc-server": {"x": -1}}))
        self.assertTrue(logs.problems(["x"]))


if __name__ == "__main__":
    unittest.main()
