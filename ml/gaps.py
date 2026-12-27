"""
UC9, coverage and traceability: exact checks, not ML (design section 14). They need no model and are reliable from
the first build.

    gRPC        the proto's RPCs against the calls the runs made, by method and status code
                (service_metrics.grpc_by_method, telemetry schema 2)
    dead letters the consumer's reasons (MessageVerifier.Problem) against the reasons the runs produced
    Kafka       the principals with ACLs (docker-compose.yml, kafka-init) against the denials the security
                tests check ("Kafka Operation Should Be Denied")
    Xray        Robot tests against their Xray keys: tests without one, keys used twice, and (given the Xray
                Tests of the project) Xray Tests with no Robot test (e.g. the 8 removed in commit 3c6e83e)
    mutants     (from phase 3d) mutants no test catches
"""

import re
from pathlib import Path

from robot.api import TestSuiteBuilder

from telemetry.contract import xray_key_pattern

ROOT = Path(__file__).resolve().parent.parent
PROTO = ROOT / "grpc-service" / "protos" / "employee.proto"
VERIFIER = ROOT / "kafka-pipeline" / "consumer-java" / "src" / "main" / "java" / "lab" / "consumer" / \
    "MessageVerifier.java"
COMPOSE = ROOT / "docker-compose.yml"
SUITES = {"gRPC service": "grpc-service/tests", "Elasticsearch": "elasticsearch-tests/tests",
          "Kafka pipeline": "kafka-pipeline/tests", "End to end": "end-to-end/tests"}
# status codes a service like this one should be seen returning to its callers, beyond OK
EXPECTED_CODES = ("NOT_FOUND", "INVALID_ARGUMENT", "ALREADY_EXISTS")
DENIED_KEYWORD = "Kafka Operation Should Be Denied"
# words in a denial test's case name -> the principal it uses
PRINCIPAL_WORDS = {"consumer": "kafka-consumer", "grpc service": "grpc-service", "tests": "robot-tests",
                   "metrics": "metrics"}


def rpcs(proto_text):
    return re.findall(r"^\s*rpc\s+(\w+)\s*\(", proto_text, re.M)


def dead_letter_reasons(java_text):
    """The reasons of MessageVerifier.Problem, e.g. unsigned, unknown-key, expired, bad-signature."""
    enum = re.search(r"enum\s+Problem\s*\{(.*?);", java_text, re.S)
    return re.findall(r'[A-Z_]+\("([a-z-]+)"\)', enum.group(1)) if enum else []


def acl_principals(compose_text):
    return sorted(set(re.findall(r"--allow-principal\s+User:([\w-]+)", compose_text)))


def robot_tests(root=ROOT):
    """[(suite, test name, tags, denial cases)] for every Robot test, read with Robot Framework's parser."""
    found = []
    for suite_name, folder in SUITES.items():
        path = root / folder
        if not path.exists():
            continue
        suite = TestSuiteBuilder(process_curdir=False).build(str(path))
        for test in suite.all_tests:
            denials = [" ".join(str(a) for a in kw.args) for kw in test.body
                       if getattr(kw, "name", None) == DENIED_KEYWORD]
            found.append((suite_name, test.name, [str(t) for t in test.tags], denials))
    return found


def observed(docs):
    """What the runs reached: {method: {code: count}} and {reason: count}, added over the builds."""
    methods, reasons, with_methods, with_services = {}, {}, 0, 0
    for doc in docs:
        m = doc["build"].get("service_metrics")
        if not m:
            continue
        with_services += 1
        for reason, n in m.get("dead_letters", {}).items():
            reasons[reason] = reasons.get(reason, 0) + n
        if "grpc_by_method" in m:
            with_methods += 1
            for method, codes in m["grpc_by_method"].items():
                for code, n in codes.items():
                    methods.setdefault(method, {})[code] = methods.setdefault(method, {}).get(code, 0) + n
    return methods, reasons, with_methods, with_services


def assess(docs, xray_tests=None, root=ROOT):
    """
    UC9 over a job's builds. xray_tests: {key: summary} of the project's Xray Tests, or None to skip that part.
    Returns the findings; each section's "text" lines are what people read.
    """
    proto = (root / PROTO.relative_to(ROOT)).read_text(encoding="utf-8")
    verifier = (root / VERIFIER.relative_to(ROOT)).read_text(encoding="utf-8")
    compose = (root / COMPOSE.relative_to(ROOT)).read_text(encoding="utf-8")
    methods, reasons, with_methods, with_services = observed(docs)
    result = {}

    all_rpcs = rpcs(proto)
    grpc = {"rpcs": all_rpcs, "builds_with_data": with_methods, "calls": methods, "text": []}
    if with_methods:
        never = [r for r in all_rpcs if r not in methods]
        codes = sorted({c for per in methods.values() for c in per})
        missing = [c for c in EXPECTED_CODES if c not in codes]
        grpc.update(never_called=never, codes_seen=codes, codes_never_seen=missing)
        grpc["text"] += [f"RPCs no test calls: {', '.join(never)}"] if never else ["every RPC is called"]
        if missing:
            grpc["text"].append(f"status codes no test receives: {', '.join(missing)}")
    else:
        grpc["text"].append("no per-method figures yet (they arrive with telemetry schema 2 and Prometheus)")
    result["grpc"] = grpc

    all_reasons = dead_letter_reasons(verifier)
    letters = {"reasons": all_reasons, "builds_with_data": with_services, "produced": reasons, "text": []}
    if with_services:
        never = [r for r in all_reasons if r not in reasons]
        letters["never_produced"] = never
        letters["text"].append(f"dead-letter reasons no test produces: {', '.join(never)}" if never
                               else "every dead-letter reason is produced")
    else:
        letters["text"].append("no service figures yet (they need the observability stack during the run)")
    result["dead_letters"] = letters

    tests = robot_tests(root)
    principals = acl_principals(compose)
    cases = [case for *_, denials in tests for case in denials]
    tested = sorted({p for case in cases for words, p in PRINCIPAL_WORDS.items() if words in case.lower()})
    untested = [p for p in principals if p not in tested]
    result["kafka"] = {"principals": principals, "denial_cases": cases, "principals_tested": tested,
                       "principals_untested": untested,
                       "text": [f"principals with no denial test: {', '.join(untested)}" if untested
                                else "every principal has a denial test"]}

    key = xray_key_pattern()
    keyed, without, used = {}, [], {}
    for suite, name, tags, _ in tests:
        keys = [t for t in tags if key.match(t)]
        if not keys:
            without.append(f"{suite}: {name}")
        for k in keys:
            used.setdefault(k, []).append(f"{suite}: {name}")
            keyed[k] = name
    twice = {k: v for k, v in used.items() if len(v) > 1}
    trace = {"robot_tests": len(tests), "without_key": without, "keys_used_twice": twice, "text": []}
    trace["text"].append(f"{len(without)} Robot tests have no Xray key" + (f": {', '.join(without)}" if without else ""))
    if twice:
        trace["text"].append("Xray keys used by two tests: " + ", ".join(sorted(twice)))
    if xray_tests is not None:
        stale = sorted((k for k in xray_tests if k not in keyed), key=lambda k: int(k.split("-")[-1]))
        missing = sorted((k for k in keyed if k not in xray_tests), key=lambda k: int(k.split("-")[-1]))
        trace.update(xray_tests=len(xray_tests), xray_without_robot=stale, robot_keys_not_in_xray=missing)
        trace["text"].append(f"Xray Tests with no Robot test: {', '.join(stale)}" if stale
                             else "every Xray Test has a Robot test")
        if missing:
            trace["text"].append(f"Robot keys that are not Xray Tests: {', '.join(missing)}")
    result["traceability"] = trace
    return result


def xray_tests(client, project):
    """{key: summary} of the project's Xray Tests (read only)."""
    return {t["jira"]["key"]: t["jira"].get("summary", "") for t in client.find_tests(f"project = {project}")}


def lines(result):
    return [line for section in ("grpc", "dead_letters", "kafka", "traceability") for line in result[section]["text"]]
