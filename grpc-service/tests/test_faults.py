"""
Tests for the gRPC server's chaos fault (grpc-slow): only LAB_FAULT=grpc-slow:<ms> adds a delay.

    .venv\\Scripts\\python.exe -m unittest discover -s grpc-service\\tests
"""

import sys
import unittest
from pathlib import Path
from unittest import mock

SERVER = Path(__file__).resolve().parents[1] / "server"
sys.path.insert(0, str(SERVER))

import faults  # noqa: E402


class FaultTest(unittest.TestCase):
    def test_only_its_own_fault_adds_a_delay(self):
        self.assertEqual(faults.delay_ms({"LAB_FAULT": "grpc-slow:300"}), 300)
        self.assertEqual(faults.delay_ms({"LAB_FAULT": "consumer-slow:300"}), 0)
        self.assertEqual(faults.delay_ms({"LAB_FAULT": "grpc-slow:x"}), 0)
        self.assertEqual(faults.delay_ms({"LAB_FAULT": "grpc-slow:600000"}), 0)
        self.assertEqual(faults.delay_ms({}), 0)

    def test_the_interceptor_waits_then_carries_on(self):
        with mock.patch("faults.time.sleep") as sleep:
            result = faults.SlowInterceptor(50).intercept_service(lambda details: "handler", None)
        sleep.assert_called_once_with(0.05)
        self.assertEqual(result, "handler")


if __name__ == "__main__":
    unittest.main()
