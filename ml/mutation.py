"""
The kill matrix and what it proves (design sections 10 and 11): UC5 signal 2, what the tests do, and UC6, test
value and order.

A mutation run (.\\run.ps1 mutation, the lab-mutation job) runs every suite once with no mutant ("none", the
baseline) and once per mutant (mutation/mutants.json). A test kills a mutant when it passes in the baseline and
fails with the mutant on. Tests that fail in the baseline are left out: they would "kill" everything.

    mutation score   mutants killed / mutants run; survivors are bugs no test notices (each one a test idea)
    fingerprint      the set of mutants a test kills: what it does. Two tests with the same non-empty set are
                     redundant in behaviour, whatever their words
    with the text    a text candidate (ml.redundancy) whose fingerprints differ is cleared: alike in words, not in
                     behaviour; one whose fingerprints match too is a strong candidate
    set cover        the fewest tests (cheapest first: most new mutants per second) that still kill every mutant
                     the whole suite kills: evidence for a person, never an automatic cut
    value            per test: mutants killed, mutants only it kills, seconds
    order (UC6)      most new mutants per second first. Scored by APFD (how early in a run each mutant is caught,
                     0 to 1) against the order the tests run in today and a random order, leaving each mutant out
                     of the ordering it is scored on, so the order never learns the answer
"""

import json
import random
from pathlib import Path

from ml import features
from telemetry import build as telemetry_build

ROOT = Path(__file__).resolve().parent.parent
MUTANTS = ROOT / "mutation" / "mutants.json"
BASELINE = "none"
SAME_BEHAVIOUR = 0.8    # Jaccard of two fingerprints for "the same behaviour"
DIFFERENT = 0.5         # below this, a text candidate is cleared
RANDOM_ORDERS = 200
MODEL = {"name": "mutation-kill-matrix", "version": "1",
         "settings": {"same_behaviour": SAME_BEHAVIOUR, "different": DIFFERENT, "random_orders": RANDOM_ORDERS,
                      "order": "greedy, most new mutants per second", "apfd": "leave one mutant out"}}


def mutant_list(path=MUTANTS):
    return {m["id"]: m for m in json.loads(Path(path).read_text(encoding="utf-8"))["mutants"]}


def read_run(output_xml, mutant):
    """One run's tests: [{key, name, suite, status, elapsed_s}] in the order they ran."""
    info = {"job": "mutation", "build": "0", "commit": "", "environment": "", "test_plan": "", "time": ""}
    doc = telemetry_build.from_output_xml(Path(output_xml).read_bytes(), f"mutation/{mutant}/output.xml", info)
    tests = sorted(doc["tests"], key=lambda t: t["started"] or "")
    return [{"key": features.test_key(t), "name": t["test_name"], "suite": t["suite"], "status": t["status"],
             "elapsed_s": t["elapsed_s"]} for t in tests]


def read_runs(folder):
    """{mutant: tests} for every results/mutation/<mutant>/output.xml."""
    runs = {}
    for path in sorted(Path(folder).glob("*/output.xml")):
        runs[path.parent.name] = read_run(path, path.parent.name)
    return runs


def kill_matrix(runs, mutants=None):
    """The matrix and the facts around it. runs: {mutant: tests}, with BASELINE among them."""
    if BASELINE not in runs:
        raise ValueError(f"no baseline run ('{BASELINE}'): the kill matrix needs the suites with no mutant")
    mutants = mutant_list() if mutants is None else mutants
    baseline = runs[BASELINE]
    reliable = [t for t in baseline if t["status"] == "PASS"]
    keys = [t["key"] for t in reliable]
    run_mutants = [m for m in runs if m != BASELINE]
    kills, no_result = {k: set() for k in keys}, {}
    for m in run_mutants:
        status = {t["key"]: t["status"] for t in runs[m]}
        no_result[m] = [k for k in keys if k not in status]
        for k in keys:
            if status.get(k) == "FAIL":
                kills[k].add(m)
    killed = sorted({m for s in kills.values() for m in s})
    survivors = [m for m in run_mutants if m not in killed]
    return {"model": MODEL["name"], "version": MODEL["version"],
            "tests": [{"key": t["key"], "name": t["name"], "suite": t["suite"], "elapsed_s": t["elapsed_s"],
                       "kills": sorted(kills[t["key"]])} for t in reliable],
            "failing_in_baseline": [t["key"] for t in baseline if t["status"] == "FAIL"],
            "mutants": run_mutants, "killed": killed,
            "survivors": [{"id": m, "description": mutants.get(m, {}).get("description", "")} for m in survivors],
            "score": round(len(killed) / len(run_mutants), 3) if run_mutants else None,
            "no_result": {m: v for m, v in no_result.items() if v}}


def jaccard(a, b):
    a, b = set(a), set(b)
    return len(a & b) / len(a | b) if a | b else 0.0


def same_behaviour(matrix, threshold=SAME_BEHAVIOUR):
    """Pairs of tests whose non-empty fingerprints are at least threshold alike, most alike first."""
    tests, pairs = matrix["tests"], []
    for i, a in enumerate(tests):
        for b in tests[i + 1:]:
            if a["kills"] and b["kills"]:
                j = jaccard(a["kills"], b["kills"])
                if j >= threshold:
                    pairs.append({"a": a["key"], "a_name": a["name"], "b": b["key"], "b_name": b["name"],
                                  "jaccard": round(j, 3), "kills": sorted(set(a["kills"]) | set(b["kills"]))})
    return sorted(pairs, key=lambda p: (-p["jaccard"], p["a"]))


def with_text(matrix, text_pairs):
    """Text candidates (ml.redundancy candidates' pairs) judged by behaviour: strong, cleared, or unknown."""
    kills = {t["key"]: t["kills"] for t in matrix["tests"]}
    judged = []
    for p in text_pairs:
        a, b = kills.get(p["candidate"]), kills.get(p["partner"])
        if a is None or b is None or not (a or b):
            verdict, j = "unknown: no mutant reaches either test", None
        else:
            j = round(jaccard(a, b), 3)
            verdict = ("strong: alike in words and in behaviour" if j >= SAME_BEHAVIOUR else
                       "cleared: alike in words, not in behaviour" if j < DIFFERENT else "weak: partly alike")
        judged.append({**p, "jaccard": j, "verdict": verdict})
    return judged


def set_cover(matrix):
    """The fewest tests, cheapest first, that kill every mutant the suite kills: (tests, seconds, all seconds)."""
    left = set(matrix["killed"])
    tests = {t["key"]: t for t in matrix["tests"]}
    chosen = []
    while left:
        best = max(tests.values(), key=lambda t: (len(left & set(t["kills"])) / max(t["elapsed_s"], 0.1),
                                                  len(left & set(t["kills"])), t["key"]))
        if not left & set(best["kills"]):
            break
        chosen.append(best["key"])
        left -= set(best["kills"])
    seconds = sum(tests[k]["elapsed_s"] for k in chosen)
    return {"tests": chosen, "seconds": round(seconds, 1),
            "all_seconds": round(sum(t["elapsed_s"] for t in matrix["tests"]), 1)}


def value(matrix):
    """Per test: mutants killed, mutants only it kills, seconds; most valuable first."""
    counts = {}
    for t in matrix["tests"]:
        for m in t["kills"]:
            counts[m] = counts.get(m, 0) + 1
    rows = [{"key": t["key"], "name": t["name"], "kills": len(t["kills"]),
             "only_it": sorted(m for m in t["kills"] if counts[m] == 1), "elapsed_s": t["elapsed_s"]}
            for t in matrix["tests"]]
    return sorted(rows, key=lambda r: (-len(r["only_it"]), -r["kills"], r["elapsed_s"], r["key"]))


def greedy_order(tests, mutants):
    """Most new mutants per second first; then the rest by kills per second, then quickest."""
    left, order, remaining = set(mutants), [], list(tests)
    while remaining:
        best = max(remaining, key=lambda t: (len(left & set(t["kills"])) / max(t["elapsed_s"], 0.1),
                                             len(set(t["kills"]) & set(mutants)) / max(t["elapsed_s"], 0.1),
                                             -t["elapsed_s"], t["key"]))
        order.append(best)
        remaining.remove(best)
        left -= set(best["kills"])
    return order


def apfd(order, mutant):
    """APFD for one mutant: 1 - TF/(n) + 1/(2n), where TF is the position of the first test that kills it."""
    n = len(order)
    first = next((i for i, t in enumerate(order, 1) if mutant in t["kills"]), None)
    return None if first is None else 1 - first / n + 1 / (2 * n)


def orders(matrix, seed=7):
    """UC6: mean APFD over the killed mutants for today's order, random orders and the greedy order."""
    tests, killed = matrix["tests"], matrix["killed"]
    if not killed or not tests:
        return {"mutants": 0}
    today = sum(apfd(tests, m) for m in killed) / len(killed)
    rng = random.Random(seed)
    total = 0.0
    for _ in range(RANDOM_ORDERS):
        shuffled = tests[:]
        rng.shuffle(shuffled)
        total += sum(apfd(shuffled, m) for m in killed) / len(killed)
    held_out = []
    for m in killed:  # the order is built without mutant m, then scored on m
        held_out.append(apfd(greedy_order(tests, [x for x in killed if x != m]), m))
    learned = sum(held_out) / len(held_out)
    full = greedy_order(tests, killed)
    return {"mutants": len(killed), "today": round(today, 3), "random": round(total / RANDOM_ORDERS, 3),
            "greedy_held_out": round(learned, 3), "order": [t["key"] for t in full]}


def analyse(runs, text_pairs=None, mutants=None):
    matrix = kill_matrix(runs, mutants)
    result = {**matrix, "same_behaviour": same_behaviour(matrix), "set_cover": set_cover(matrix),
              "value": value(matrix), "orders": orders(matrix)}
    if text_pairs is not None:
        result["with_text"] = with_text(matrix, text_pairs)
    return result


def lines(result):
    out = [f"Mutation score: {len(result['killed'])} of {len(result['mutants'])} mutants killed"
           + (f" ({result['score']:.0%})" if result["score"] is not None else "")
           + f" by {len(result['tests'])} tests that pass without a mutant"]
    if result["failing_in_baseline"]:
        out.append(f"  left out (failing with no mutant): {', '.join(result['failing_in_baseline'])}")
    for s in result["survivors"]:
        out.append(f"  survived: {s['id']}: {s['description']}  (no test notices: a test idea)")
    for m, missing in result["no_result"].items():
        out.append(f"  {m}: no result for {len(missing)} tests (the run stopped early?)")
    cover = result["set_cover"]
    if cover["tests"]:
        out.append(f"  set cover: {len(cover['tests'])} tests ({cover['seconds']} s of {cover['all_seconds']} s) "
                   f"still kill every killed mutant: {', '.join(cover['tests'])}")
    for p in result["same_behaviour"][:8]:
        out.append(f"  same behaviour ({p['jaccard']:.0%}): {p['a']} {p['a_name']}  ~  {p['b']} {p['b_name']}")
    none = [t["key"] for t in result["tests"] if not t["kills"]]
    if none:
        out.append(f"  {len(none)} tests kill no mutant (they may test what no mutant touches): "
                   + ", ".join(none[:12]) + (" ..." if len(none) > 12 else ""))
    o = result["orders"]
    if o.get("mutants"):
        out.append(f"  order (UC6, APFD: 1 = every mutant caught by the first test): today {o['today']:.2f}, "
                   f"random {o['random']:.2f}, most-new-mutants-per-second {o['greedy_held_out']:.2f} "
                   "(each mutant left out of the order it is scored on)")
    for j in result.get("with_text", []):
        out.append(f"  text pair {j['candidate']} ~ {j['partner']}: {j['verdict']}"
                   + (f" (fingerprints {j['jaccard']:.0%} alike)" if j["jaccard"] is not None else ""))
    return out
