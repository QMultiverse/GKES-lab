"""
Tests for the gRPC server's chaos fault (grpc-slow): only LAB_FAULT=grpc-slow:<ms> adds a delay.

    .venv\\Scripts\\python.exe -m pytest grpc-service\\tests\\test_faults.py
"""

import faults

def test_only_its_own_fault_adds_a_delay():
    assert faults.delay_ms({"LAB_FAULT": "grpc-slow:300"}) == 300
    assert faults.delay_ms({"LAB_FAULT": "consumer-slow:300"}) == 0
    assert faults.delay_ms({"LAB_FAULT": "grpc-slow:x"}) == 0
    assert faults.delay_ms({"LAB_FAULT": "grpc-slow:600000"}) == 0
    assert faults.delay_ms({}) == 0


def test_the_interceptor_waits_then_carries_on(mocker):
    sleep = mocker.patch("faults.time.sleep")
    result = faults.SlowInterceptor(50).intercept_service(lambda details: "handler", None)
    sleep.assert_called_once_with(0.05)
    assert result == "handler"

