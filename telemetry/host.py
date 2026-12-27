"""
The PC's state when a suite starts (stage 3, docs/design/stage-3-machine-learning.md): free and total memory and
the memory load, so a slow build on a busy PC is told apart from a slow service (build lab-all #21 ran just after
the PC woke from standby, with 0.4 GB free).

    python -m telemetry host --suite kafka      writes results/kafka/host.json (run.ps1 does it before each suite)

The telemetry keeps the sample as build.host; for "all" (the merged run) the earliest suite's sample. No package
is needed: Windows is asked through GlobalMemoryStatusEx, Linux through /proc/meminfo. Anything else gives nulls.
"""

import ctypes
import json
import os
from datetime import datetime, timezone
from pathlib import Path

FILE_NAME = "host.json"
FIELDS = ("sampled", "cpu_count", "free_memory_mb", "total_memory_mb", "memory_load_pct")


class _MemoryStatus(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def _windows():
    status = _MemoryStatus()
    status.dwLength = ctypes.sizeof(_MemoryStatus)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return None, None, None
    return status.ullAvailPhys // 2**20, status.ullTotalPhys // 2**20, int(status.dwMemoryLoad)


def _linux(meminfo="/proc/meminfo"):
    values = {}
    with open(meminfo, encoding="ascii") as f:
        for line in f:
            name, _, rest = line.partition(":")
            values[name] = int(rest.split()[0]) // 1024  # kB -> MB
    free, total = values.get("MemAvailable"), values.get("MemTotal")
    load = round(100 * (1 - free / total)) if free is not None and total else None
    return free, total, load


def sample():
    """The PC's state now."""
    free = total = load = None
    try:
        if os.name == "nt":
            free, total, load = _windows()
        elif os.path.exists("/proc/meminfo"):
            free, total, load = _linux()
    except (OSError, ValueError, AttributeError):
        pass
    return {"sampled": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
            "cpu_count": os.cpu_count(), "free_memory_mb": free, "total_memory_mb": total,
            "memory_load_pct": load}


def write(folder):
    """Writes folder/host.json with a sample taken now; returns its path."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / FILE_NAME
    target.write_text(json.dumps(sample(), indent=1), encoding="utf-8")
    return target


def pick(results, suite):
    """The sample for a suite's telemetry: its own host.json; for "all", the earliest of the suites'. Or None."""
    results = Path(results)
    paths = [results / suite / FILE_NAME] if suite != "all" else sorted(results.glob(f"*/{FILE_NAME}"))
    samples = []
    for path in paths:
        try:
            found = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not problems(found):
            samples.append(found)
    return min(samples, key=lambda s: s["sampled"]) if samples else None


def problems(host):
    """Every way a build.host object breaks the contract (empty when it meets it, or is null)."""
    if host is None:
        return []
    if not isinstance(host, dict):
        return ["build: host is not an object"]
    found = [f"build: host.{k} is missing" for k in FIELDS if k not in host]
    found += [f"build: host.{k} is not a known key" for k in host if k not in FIELDS]
    if not isinstance(host.get("sampled"), str):
        found.append("build: host.sampled must be a time")
    for k in FIELDS[1:]:
        v = host.get(k)
        if v is not None and (isinstance(v, bool) or not isinstance(v, int) or v < 0):
            found.append(f"build: host.{k} must be a whole number, zero or more, or null")
    return found
