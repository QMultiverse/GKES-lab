"""
A build's telemetry, from its Robot output.xml alone:

    tests   one entry per test: suite, Xray key, tags, status, start, duration, failure message
    waits   one entry per innermost "Wait ..." keyword: the time the pipeline took to deliver what the test waited
            for (e.g. Kafka -> consumer -> Elasticsearch), and how many checks it needed
    build   totals, durations per suite, the Pabot setting, the Xray Test Execution, Robot's version; and
            service_metrics: what the services did during the run, asked of Prometheus (snapshot.py), or null
            when the observability stack is not running; host: the PC's free memory when the run started
            (host.py); fault_injection and mutant: a fault or planted defect switched on for this build
            (stage 3: such builds are labelled data, never normal ones), or null

Written to results/<suite>/telemetry.json, where the evidence package zips it with the rest of the results.
"""

import hashlib
import json
import os
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from telemetry.contract import SCHEMA_VERSION, TelemetryError, check, xray_key_pattern

FILE_NAME = "telemetry.json"
FAILURE_CHARS = 500  # enough to recognise a failure; keeps long logs (and anything in them) out
RETRY_KEYWORD = "Wait Until Keyword Succeeds"  # its attempts are its child keywords, not "waiting for" messages


def utc(robot_time):
    """Robot's local start time (2026-12-26T00:44:02.852206) as UTC: 2026-12-26T00:44:02.852Z."""
    if not robot_time:
        return ""
    return datetime.fromisoformat(robot_time).astimezone(timezone.utc).isoformat(timespec="milliseconds") \
        .replace("+00:00", "Z")


def _status(element):
    status = element.find("status")
    if status is None or status.get("elapsed") is None:
        raise TelemetryError("output.xml has no elapsed times: it needs Robot Framework 7 or later")
    return status


def _tests(suite, chain):
    """(test, the suite chain from the top) for every test below suite."""
    chain = chain + [suite]
    for test in suite.findall("test"):
        yield test, chain
    for child in suite.findall("suite"):
        yield from _tests(child, chain)


def _suite_of(chain):
    """The suite a test belongs to, as named in the report: the one above its file's suite, e.g. "Kafka pipeline"
    (a single suite's run has that name at the top; the merged run has the four suites below the top)."""
    return chain[-2] if len(chain) >= 2 else chain[-1]


def _is_wait(element):
    return element.tag == "kw" and (element.get("name") or "").startswith("Wait")


def _waits(element, parent_keyword=None):
    """The innermost "Wait ..." keywords below element, each with the keyword it was called from."""
    for child in element:
        if _is_wait(child) and not any(_is_wait(k) for k in child.iter("kw") if k is not child):
            yield child, parent_keyword
            continue
        yield from _waits(child, child.get("name") if child.tag == "kw" else parent_keyword)


def _polls(keyword):
    """How many checks a wait needed: attempts of Wait Until Keyword Succeeds; otherwise 1 + "waiting for" lines."""
    if keyword.get("name") == RETRY_KEYWORD:
        return max(1, len(keyword.findall("kw")))
    return 1 + sum(1 for m in keyword.iter("msg") if "waiting for" in (m.text or "").lower())


def from_output_xml(data, output_xml, info, xray_execution=None, parallel_tests=None, fault_injection=None,
                    mutant=None, host=None):
    """
    The telemetry document for one build. data: output.xml's bytes; output_xml: its path in the evidence (e.g.
    all/output.xml); info: evidence.bundle.build_info() (or the manifest of an older zip).
    """
    try:
        root = ET.fromstring(data)
    except ET.ParseError as error:
        raise TelemetryError(f"{output_xml} is not valid XML: {error}") from error
    top = root.find("suite")
    if top is None:
        raise TelemetryError(f"{output_xml} holds no suite")
    key = xray_key_pattern()
    tests, waits, suites = [], [], {}
    for test, chain in _tests(top, []):
        suite = _suite_of(chain)
        suites[suite.get("name")] = round(float(_status(suite).get("elapsed")), 3)
        tags = [t.text or "" for t in test.findall("tag")]
        xray = next((t for t in tags if key.match(t)), None)
        status = _status(test)
        message = (status.text or "").strip()
        tests.append({
            "suite": suite.get("name"),
            "test_id": test.get("id"),
            "test_name": test.get("name"),
            "xray_key": xray,
            "tags": sorted(t for t in tags if t != xray),
            "status": status.get("status"),
            "started": utc(status.get("start")),
            "elapsed_s": round(float(status.get("elapsed")), 3),
            "failure": message[:FAILURE_CHARS] if status.get("status") != "PASS" and message else None,
        })
        for keyword, parent in _waits(test):
            wait_status = _status(keyword)
            waits.append({
                "test_id": test.get("id"),
                "xray_key": xray,
                "keyword": keyword.get("name"),
                "parent_keyword": parent,
                "elapsed_s": round(float(wait_status.get("elapsed")), 3),
                "polls": _polls(keyword),
                "status": "PASS" if wait_status.get("status") == "PASS" else
                          "SKIP" if wait_status.get("status") in ("SKIP", "NOT RUN") else "FAIL",
            })
    total = root.find("./statistics/total/stat")
    version = re.search(r"\d+\.\d+(\.\d+)?", root.get("generator", ""))
    top_status = _status(top)
    build = {
        "job": str(info.get("job", "")),
        "build": str(info.get("build", "")),
        "commit": str(info.get("commit", "")),
        "environment": str(info.get("environment") or ""),
        "test_plan": str(info.get("test_plan") or ""),
        "build_time": str(info.get("time", "")),
        # a merged report (rebot) keeps no start for the top suite: then the first test's start
        "started": utc(top_status.get("start")) or min((t["started"] for t in tests if t["started"]), default=""),
        "passed": int(total.get("pass", 0)) if total is not None else 0,
        "failed": int(total.get("fail", 0)) if total is not None else 0,
        "skipped": int(total.get("skip", 0)) if total is not None else 0,
        "elapsed_s": round(float(top_status.get("elapsed")), 3),
        "suite_elapsed": suites,
        "parallel_tests": parallel_tests,
        "xray_test_execution": xray_execution,
        "robot_version": version.group(0) if version else "",
        "service_metrics": None,
        "fault_injection": fault_injection,
        "mutant": mutant,
        "host": host,
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "source": {"output_xml": output_xml, "sha256": hashlib.sha256(data).hexdigest()},
        "build": build,
        "tests": tests,
        "waits": waits,
    }


def parallel_tests():
    """The Pabot setting of this run (Jenkins' PARALLEL_TESTS parameter), or None when not known."""
    value = (os.environ.get("PARALLEL_TESTS") or "").strip()
    return int(value) if value.isdigit() else None


def switched_on(name):
    """The value of a stage 3 switch (LAB_FAULT, LAB_MUTANT), or None when it is unset, empty or "none"."""
    value = (os.environ.get(name) or "").strip()
    return value if value and value.lower() != "none" else None


def write(suite, results=None, snapshot=None):
    """
    Builds results/<suite>/telemetry.json from results/<suite>/output.xml and returns (path, document, note). An
    old file is removed first, so a failed run never leaves an earlier build's telemetry to be uploaded. Raises
    TelemetryError (and writes nothing) when the output cannot be read or breaks the contract. note says why
    service_metrics is null, when it is.
    """
    from evidence import bundle  # the build's identity and Xray execution, exactly as the evidence has them
    from telemetry import host as host_sample
    from telemetry import logs as log_templates
    from telemetry import snapshot as service_snapshot

    results = results or bundle.RESULTS
    folder = results / suite
    target = folder / FILE_NAME
    target.unlink(missing_ok=True)
    output = folder / "output.xml"
    if not output.exists():
        raise TelemetryError(f"{output} not found: did the tests run?")
    doc = from_output_xml(output.read_bytes(), f"{suite}/output.xml", bundle.build_info(),
                          bundle.xray_execution(suite, results), parallel_tests(), switched_on("LAB_FAULT"),
                          switched_on("LAB_MUTANT"), host_sample.pick(results, suite))
    doc["build"]["service_metrics"], note = (snapshot or service_snapshot.take)(doc["build"]["started"])
    summary = log_templates.summarize(folder / log_templates.FOLDER)  # the services' logs, saved by run.ps1
    if summary is not None:
        doc["build"]["log_templates"] = summary
    check(doc)
    target.write_text(json.dumps(doc, indent=1), encoding="utf-8")
    return target, doc, note
