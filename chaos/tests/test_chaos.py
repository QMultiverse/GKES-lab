"""
Tests for the chaos faults' parsing and safety limits (nothing here touches Docker).

    .venv\\Scripts\\python.exe -m unittest discover -s chaos\\tests -t .
"""

import contextlib
import io
import unittest

import chaos
from chaos.__main__ import MEMORY_RESERVE_MB, main, memory_to_hold


class ParseTest(unittest.TestCase):
    def test_faults(self):
        self.assertIsNone(chaos.parse(None))
        self.assertIsNone(chaos.parse(" none "))
        self.assertEqual(chaos.parse("es-pause:30"), ("es-pause", 30.0))
        self.assertEqual(chaos.parse("es-starved:0.25"), ("es-starved", 0.25))
        for bad in ("disk-full:1", "es-pause", "es-pause:x", "es-pause:0"):
            with self.assertRaises(chaos.FaultError):
                chaos.parse(bad)

    def test_components_and_choices(self):
        self.assertEqual(chaos.component("host-memory:4"), "host")
        self.assertEqual(chaos.component("dead-letter-flood:50"), "consumer")
        self.assertIsNone(chaos.component("none"))
        faults = chaos.all_faults()
        self.assertEqual(len(faults), 14)  # 7 scenarios at 2 intensities
        self.assertIn("es-starved:0.25", faults)

    def test_delays_only_for_their_own_scenario(self):
        self.assertEqual(chaos.delay_ms("grpc-slow", {"LAB_FAULT": "grpc-slow:300"}), 300)
        self.assertEqual(chaos.delay_ms("consumer-slow", {"LAB_FAULT": "grpc-slow:300"}), 0)
        self.assertEqual(chaos.delay_ms("grpc-slow", {"LAB_FAULT": "nonsense"}), 0)
        self.assertEqual(chaos.delay_ms("grpc-slow", {}), 0)


class SafetyTest(unittest.TestCase):
    def test_memory_always_leaves_the_reserve_free(self):
        self.assertEqual(memory_to_hold(4, 10_000), 4096)
        self.assertEqual(memory_to_hold(8, 6_000), 6_000 - MEMORY_RESERVE_MB)
        self.assertEqual(memory_to_hold(4, 1_000), 0)

    def test_check_and_list(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(main(["check", "kafka-pause:15"]), 0)
            self.assertEqual(main(["list"]), 0)
            self.assertEqual(main(["before", "none"]), 0)  # no fault: nothing to do
        self.assertIn("kafka-pause at 15 s", out.getvalue())
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["check", "disk-full:1"]), 1)


if __name__ == "__main__":
    unittest.main()
