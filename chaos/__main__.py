"""
Applies a chaos fault around a test run (run.ps1 calls these; LAB_FAULT=<scenario>:<intensity>, see chaos/__init__):

    python -m chaos check  [FAULT]   is the fault valid? (default: LAB_FAULT)
    python -m chaos list             every scenario and intensity
    python -m chaos before [FAULT]   before the tests: es-starved limits Elasticsearch's CPUs
    python -m chaos during [FAULT]   while the tests run (started in the background, stopped by run.ps1):
                                     es-pause / kafka-pause, dead-letter-flood, host-memory
    python -m chaos after  [FAULT]   after the tests: everything back as it was (unpause, CPUs unlimited)

Delays (grpc-slow, consumer-slow) need nothing here: the services read LAB_FAULT. Every step says what it did.
"""

import argparse
import ctypes
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from chaos import SCENARIOS, FaultError, parse

ROOT = Path(__file__).resolve().parent.parent
CONTAINERS = {"es-pause": "lab-elasticsearch", "es-starved": "lab-elasticsearch", "kafka-pause": "lab-kafka"}
PAUSE_AFTER_S = 30          # into the tests, so the suites are busy when a service stops
MEMORY_RESERVE_MB = 1536    # host-memory never leaves less free
HOLD_AT_MOST_S = 1800       # a forgotten helper lets go by itself


def say(text):
    print(f"chaos: {text}", flush=True)


def docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise FaultError(f"docker {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout.strip()


def free_memory_mb():
    if os.name == "nt":
        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong), ("total", ctypes.c_ulonglong),
                        ("free", ctypes.c_ulonglong), ("page_total", ctypes.c_ulonglong),
                        ("page_free", ctypes.c_ulonglong), ("virtual_total", ctypes.c_ulonglong),
                        ("virtual_free", ctypes.c_ulonglong), ("extended", ctypes.c_ulonglong)]
        status = Status()
        status.length = ctypes.sizeof(Status)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        return status.free // (1024 * 1024)
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


def memory_to_hold(wanted_gb, free_mb):
    """MB to hold: what was asked, but never leaving less than MEMORY_RESERVE_MB free."""
    return max(0, min(int(wanted_gb * 1024), free_mb - MEMORY_RESERVE_MB))


def hold_memory(wanted_gb):
    mb = memory_to_hold(wanted_gb, free_memory_mb())
    if mb < int(wanted_gb * 1024):
        say(f"holding {mb} MB, not {wanted_gb:g} GB: {MEMORY_RESERVE_MB} MB must stay free")
    blocks = []
    for _ in range(mb // 64):
        block = bytearray(64 * 1024 * 1024)
        block[::4096] = b"\x01" * len(block[::4096])  # touch every page, so the memory is really used
        blocks.append(block)
    say(f"holding {len(blocks) * 64} MB until stopped (at most {HOLD_AT_MOST_S // 60} minutes)")
    time.sleep(HOLD_AT_MOST_S)


def flood(count):
    sys.path.insert(0, str(ROOT / "kafka-pipeline" / "libraries"))
    from java_kafka_client import JavaKafkaClient
    run_id = f"chaos-flood-{uuid.uuid4().hex[:8]}"
    problems = ["unsigned", "expired"]
    messages = [{"topic": "employee-events", "key": f"{run_id}-{i}",
                 "value": json.dumps({"test_id": run_id, "name": "flood", "n": i}), "problem": problems[i % 2]}
                for i in range(int(count))]
    for start in range(0, len(messages), 100):
        JavaKafkaClient().produce(messages[start:start + 100])
    say(f"sent {len(messages)} unsigned and expired messages (test_id {run_id}) to employee-events")


def pause(container, seconds):
    say(f"pausing {container} in {PAUSE_AFTER_S} s, for {seconds:g} s")
    time.sleep(PAUSE_AFTER_S)
    docker("pause", container)
    say(f"{container} paused")
    try:
        time.sleep(seconds)
    finally:
        docker("unpause", container)
        say(f"{container} running again")


def before(scenario, intensity):
    if scenario == "es-starved":
        docker("update", "--cpus", f"{intensity:g}", CONTAINERS[scenario])
        say(f"{CONTAINERS[scenario]} limited to {intensity:g} CPUs")


def during(scenario, intensity):
    if scenario in ("es-pause", "kafka-pause"):
        pause(CONTAINERS[scenario], intensity)
    elif scenario == "dead-letter-flood":
        flood(intensity)
    elif scenario == "host-memory":
        hold_memory(intensity)


def after(scenario, intensity):
    if scenario == "es-starved":
        docker("update", "--cpus", "0", CONTAINERS[scenario])
        say(f"{CONTAINERS[scenario]} CPUs unlimited again")
    if scenario in ("es-pause", "kafka-pause"):
        state = docker("inspect", "-f", "{{.State.Paused}}", CONTAINERS[scenario])
        if state == "true":
            docker("unpause", CONTAINERS[scenario])
            say(f"{CONTAINERS[scenario]} was still paused: running again")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m chaos", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=["check", "list", "before", "during", "after"])
    parser.add_argument("fault", nargs="?", help="<scenario>:<intensity>; default: LAB_FAULT")
    args = parser.parse_args(argv)
    if args.step == "list":
        for name, spec in SCENARIOS.items():
            print(f"{name:<18} {', '.join(f'{i:g}' for i in spec['intensities'])} {spec['unit']:<8} "
                  f"({spec['component']}): {spec['how']}")
        return 0
    try:
        fault = parse(args.fault if args.fault is not None else os.environ.get("LAB_FAULT"))
        if fault is None:
            if args.step == "check":
                say("no fault")
            return 0
        if args.step == "check":
            say(f"{fault[0]} at {fault[1]:g} {SCENARIOS[fault[0]]['unit']}: {SCENARIOS[fault[0]]['how']}")
        else:
            {"before": before, "during": during, "after": after}[args.step](*fault)
        return 0
    except (FaultError, OSError, subprocess.SubprocessError) as error:
        print(f"chaos: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
