"""
Tests for the chaos faults' parsing and safety limits (nothing here touches Docker).

    .venv\\Scripts\\python.exe -m pytest chaos\\tests
"""

import pytest

import chaos
from chaos.__main__ import MEMORY_RESERVE_MB, main, memory_to_hold

def test_faults():
    assert chaos.parse(None) is None
    assert chaos.parse(" none ") is None
    assert chaos.parse("es-pause:30") == ("es-pause", 30.0)
    assert chaos.parse("es-starved:0.25") == ("es-starved", 0.25)
    for bad in ("disk-full:1", "es-pause", "es-pause:x", "es-pause:0"):
        with pytest.raises(chaos.FaultError):
            chaos.parse(bad)


def test_components_and_choices():
    assert chaos.component("host-memory:4") == "host"
    assert chaos.component("dead-letter-flood:50") == "consumer"
    assert chaos.component("none") is None
    faults = chaos.all_faults()
    assert len(faults) == 14  # 7 scenarios at 2 intensities
    assert "es-starved:0.25" in faults


def test_delays_only_for_their_own_scenario():
    assert chaos.delay_ms("grpc-slow", {"LAB_FAULT": "grpc-slow:300"}) == 300
    assert chaos.delay_ms("consumer-slow", {"LAB_FAULT": "grpc-slow:300"}) == 0
    assert chaos.delay_ms("grpc-slow", {"LAB_FAULT": "nonsense"}) == 0
    assert chaos.delay_ms("grpc-slow", {}) == 0


def test_memory_always_leaves_the_reserve_free():
    assert memory_to_hold(4, 10_000) == 4096
    assert memory_to_hold(8, 6_000) == 6_000 - MEMORY_RESERVE_MB
    assert memory_to_hold(4, 1_000) == 0


def test_check_and_list(capsys):
    assert main(["check", "kafka-pause:15"]) == 0
    assert main(["list"]) == 0
    assert main(["before", "none"]) == 0  # no fault: nothing to do
    assert "kafka-pause at 15 s" in capsys.readouterr().out
    assert main(["check", "disk-full:1"]) == 1

