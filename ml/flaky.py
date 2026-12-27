"""
UC4, flaky tests: does a test fail by chance, or is it broken, and how sure are we? (design section 9)

Each test's failure rate is a Beta posterior over its passes and fails (Jeffreys prior, Beta(0.5, 0.5)), reported
with a 90% credible interval: "3% (0.6-9%) over 34 builds". Then:

    broken      its failures form one unbroken run up to the latest build (at least 2): a regression, for
                UC2 and UC3, not chance
    failing     it failed in the latest build only: too early to tell broken from flaky
    flaky       it passed and failed on the same commit, or its failures are scattered between passes
    failed once a single failure followed by passes, on a different commit: too little to call
    near-flaky  it always passed, but its waits often needed 3 or more polls: an early warning

Skipped tests and builds with a fault or mutant switched on are left out: their failures are caused on purpose.
"""

from scipy.stats import beta

from ml import features
from ml.dataset import build_number

CREDIBLE = 0.90
PRIOR = 0.5            # Jeffreys
NEAR_FLAKY_POLLS = 3
MODEL = {"name": "flaky-tests-beta-binomial", "version": "1",
         "settings": {"prior": f"Beta({PRIOR}, {PRIOR})", "credible": CREDIBLE, "near_flaky_polls": NEAR_FLAKY_POLLS}}


def interval(fails, runs, credible=CREDIBLE):
    """(rate, low, high): the posterior mean and the central credible interval of a failure rate."""
    a, b = PRIOR + fails, PRIOR + runs - fails
    tail = (1 - credible) / 2
    return a / (a + b), float(beta.ppf(tail, a, b)), float(beta.ppf(1 - tail, a, b))


def histories(docs):
    """{test key: [(build, commit, status, most polls of its waits)]} in build order."""
    found = {}
    for doc in sorted(docs, key=build_number):
        polls = {}
        for w in doc["waits"]:
            polls[w["test_id"]] = max(polls.get(w["test_id"], 0), w["polls"])
        for t in doc["tests"]:
            if t["status"] in ("PASS", "FAIL"):
                found.setdefault(features.test_key(t), []).append(
                    (build_number(doc), doc["build"]["commit"], t["status"], polls.get(t["test_id"], 0),
                     t["test_name"], t.get("failure")))
    return found


def classify(runs):
    statuses = [r[2] for r in runs]
    fails = statuses.count("FAIL")
    if not fails:
        polls = sorted(r[3] for r in runs)
        if polls and polls[len(polls) // 2] >= NEAR_FLAKY_POLLS:
            return "near-flaky"
        return "stable"
    by_commit = {}
    for _, commit, status, *_ in runs:
        by_commit.setdefault(commit, set()).add(status)
    if any(s == {"PASS", "FAIL"} for s in by_commit.values()):
        return "flaky"
    first_fail = statuses.index("FAIL")
    if fails >= 2 and all(s == "FAIL" for s in statuses[first_fail:]):
        return "broken"
    if fails == 1 and statuses[-1] == "PASS":
        return "failed once"
    if statuses[-1] == "FAIL" and fails == 1:
        return "failing"
    return "flaky"


def assess(docs, current=None):
    """
    UC4 over a job's normal builds: the tests that are not simply stable, most worrying first. current: the test
    keys of the build being judged, to leave out tests that have since been removed.
    """
    order = {"broken": 0, "failing": 1, "flaky": 2, "failed once": 3, "near-flaky": 4}
    found = []
    for key, runs in histories(docs).items():
        if current is not None and key not in current:
            continue
        verdict = classify(runs)
        if verdict == "stable":
            continue
        fails = sum(1 for r in runs if r[2] == "FAIL")
        rate, low, high = interval(fails, len(runs))
        last_fail = next((r for r in reversed(runs) if r[2] == "FAIL"), None)
        item = {"test": key, "name": runs[-1][4], "verdict": verdict, "runs": len(runs), "fails": fails,
                "rate": round(rate, 4), "low": round(low, 4), "high": round(high, 4),
                "last_failure_build": last_fail[0] if last_fail else None,
                "last_failure": (last_fail[5] or "")[:200] if last_fail else None}
        if verdict == "broken":
            first = next(r for r in runs if r[2] == "FAIL" and all(x[2] == "FAIL" for x in runs[runs.index(r):]))
            item["since_build"] = first[0]
        if verdict == "near-flaky":
            item["median_polls"] = sorted(r[3] for r in runs)[len(runs) // 2]
        item["text"] = _text(item)
        found.append(item)
    found.sort(key=lambda i: (order[i["verdict"]], -i["rate"]))
    return {"model": MODEL["name"], "version": MODEL["version"], "builds": len(docs), "tests": found}


def _text(i):
    rate = f"{100 * i['rate']:.0f}% ({100 * i['low']:.1f} to {100 * i['high']:.0f}%) over {i['runs']} builds"
    if i["verdict"] == "broken":
        return f"{i['test']} {i['name']}: broken since build {i['since_build']} ({i['fails']} failures in a row)"
    if i["verdict"] == "near-flaky":
        return f"{i['test']} {i['name']}: passes, but its waits usually need {i['median_polls']} polls"
    return f"{i['test']} {i['name']}: {i['verdict']}, failure rate {rate}"
