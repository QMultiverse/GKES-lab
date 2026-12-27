"""
The contract a telemetry document must meet before it is written: every field present with the right type,
sensible values, and test counts that agree with the build's totals. A document that fails is not written.
"""

import os
import re

SCHEMA_VERSION = 2
# 1: stage 1 and 2. 2 adds build.fault_injection, build.mutant and build.host (stage 3), and optionally
# build.log_templates; older documents, e.g. in the evidence bucket, stay readable
SUPPORTED_VERSIONS = (1, 2)
STATUSES = {"PASS", "FAIL", "SKIP"}

NUMBER = (int, float)
TEXT = (str,)
OPTIONAL_TEXT = (str, type(None))

BUILD_FIELDS = {
    "job": TEXT, "build": TEXT, "commit": TEXT, "environment": TEXT, "test_plan": TEXT, "build_time": TEXT,
    "started": TEXT, "passed": (int,), "failed": (int,), "skipped": (int,), "elapsed_s": NUMBER,
    "suite_elapsed": (dict,), "parallel_tests": (int, type(None)), "xray_test_execution": OPTIONAL_TEXT,
    "robot_version": TEXT, "service_metrics": (dict, type(None)),
}
BUILD_FIELDS_V2 = {"fault_injection": OPTIONAL_TEXT, "mutant": OPTIONAL_TEXT, "host": (dict, type(None))}
TEST_FIELDS = {
    "suite": TEXT, "test_id": TEXT, "test_name": TEXT, "xray_key": OPTIONAL_TEXT, "tags": (list,),
    "status": TEXT, "started": TEXT, "elapsed_s": NUMBER, "failure": OPTIONAL_TEXT,
}
WAIT_FIELDS = {
    "test_id": TEXT, "xray_key": OPTIONAL_TEXT, "keyword": TEXT, "parent_keyword": OPTIONAL_TEXT,
    "elapsed_s": NUMBER, "polls": (int,), "status": TEXT,
}


class TelemetryError(Exception):
    """Telemetry could not be made or does not meet the contract: nothing is written."""


def xray_key_pattern():
    """An Xray test key of the lab's Jira project, e.g. SCRUM-64 (project from XRAY_PROJECT_KEY, default SCRUM)."""
    project = re.escape(os.environ.get("XRAY_PROJECT_KEY") or "SCRUM")
    return re.compile(rf"^{project}-\d+$")


def _fields(record, spec, where):
    problems = []
    for name, types in spec.items():
        if name not in record:
            problems.append(f"{where}: {name} is missing")
        elif isinstance(record[name], bool) or not isinstance(record[name], types):
            problems.append(f"{where}: {name} has type {type(record[name]).__name__}")
    return problems


def problems(doc):
    """Every way doc breaks the contract, as readable lines; empty when it meets it."""
    if not isinstance(doc, dict):
        return ["the document is not an object"]
    found = []
    version = doc.get("schema_version")
    if version not in SUPPORTED_VERSIONS:
        found.append(f"schema_version is {version!r}, expected one of {SUPPORTED_VERSIONS}")
    source = doc.get("source")
    if not (isinstance(source, dict) and isinstance(source.get("output_xml"), str)
            and re.fullmatch(r"[0-9a-f]{64}", str(source.get("sha256")))):
        found.append("source must name the output.xml and its SHA-256")
    build = doc.get("build")
    if not isinstance(build, dict):
        return found + ["build is missing"]
    found += _fields(build, BUILD_FIELDS, "build")
    from telemetry import host, logs, snapshot  # their own rules: known keys, numbers zero or more, reasons with counts
    found += snapshot.problems(build.get("service_metrics"))
    if version == 2:
        found += _fields(build, BUILD_FIELDS_V2, "build")
        found += host.problems(build.get("host"))
        found += logs.problems(build.get("log_templates"))  # optional: present when the run saved its logs
    key = xray_key_pattern()
    for name, spec in (("tests", TEST_FIELDS), ("waits", WAIT_FIELDS)):
        records = doc.get(name)
        if not isinstance(records, list):
            found.append(f"{name} is missing")
            continue
        for record in records:
            where = f"{name}: {record.get('test_id', '?') if isinstance(record, dict) else '?'}"
            if not isinstance(record, dict):
                found.append(f"{where}: not an object")
                continue
            found += _fields(record, spec, where)
            if record.get("status") not in STATUSES:
                found.append(f"{where}: status {record.get('status')!r} is not PASS, FAIL or SKIP")
            if isinstance(record.get("elapsed_s"), NUMBER) and record["elapsed_s"] < 0:
                found.append(f"{where}: elapsed_s is negative")
            if record.get("xray_key") is not None and not key.match(str(record["xray_key"])):
                found.append(f"{where}: xray_key {record['xray_key']!r} is not a key of the Jira project")
    tests = doc.get("tests") if isinstance(doc.get("tests"), list) else []
    for status, total in (("PASS", "passed"), ("FAIL", "failed"), ("SKIP", "skipped")):
        counted = sum(1 for t in tests if isinstance(t, dict) and t.get("status") == status)
        if isinstance(build.get(total), int) and counted != build[total]:
            found.append(f"{counted} tests have status {status}, but the build's total {total} is {build[total]}")
    return found


def check(doc):
    """Raises TelemetryError listing every problem, if doc breaks the contract."""
    found = problems(doc)
    if found:
        shown = "; ".join(found[:5]) + (f"; and {len(found) - 5} more" if len(found) > 5 else "")
        raise TelemetryError(f"telemetry breaks its contract: {shown}")
