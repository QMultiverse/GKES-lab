"""
The full evaluation (design sections 15 and 24): every use case scored on the data there is, with the counts,
as JSON and as a results document (Markdown). Run by lab-ml-train (Jenkins, weekly and after chaos or mutation
runs) and locally with python -m ml evaluate.

    UC1  detection on chaos builds (each judged against the normal builds before it) and false alarms on
         normal builds (each judged against the normal builds before it)
    UC2  the changes found over the normal history, and whether a reset point in baselines.csv was found
    UC3  top-1 and top-3 accuracy of PageRank and the baseline on chaos and labelled builds
    UC4  tests of note, with credible intervals
    UC5  the 8 tests removed in review, scored (redundancy.score_review)
    UC6  the latest mutation run, when given
    UC7  rolling-origin error and coverage per comparison group, against "the same as last build"
    UC8  failure-cluster purity and nearest-cluster accuracy on labelled failures

A metric with too few cases says so: nothing is claimed from fewer than MIN_CASES.
"""

from collections import Counter

from ml import baselines, changepoint, features, flaky, forest, health, rootcause, runtime, triage
from ml.dataset import build_number

MIN_CASES = 5


def _ratio(hits, total):
    return round(hits / total, 3) if total else None


def _component_of(doc, labelled):
    b = doc["build"]
    if b.get("fault_injection"):
        import chaos
        try:
            return chaos.component(b["fault_injection"])
        except chaos.FaultError:
            return None
    label = labelled.get((b["job"], str(b["build"])))
    return label["component"] if label else None


def detection(docs, labelled, baseline_docs=None):
    """UC1 on labelled builds (chaos and labels.csv) and false alarms on normal ones, with UC3 alongside."""
    baseline_docs = baseline_docs if baseline_docs is not None else docs
    normal = sorted((d for d in baseline_docs if features.is_normal(d, labelled)), key=build_number)
    # a labelled build (often another job, e.g. lab-chaos) is judged against the normal builds of the same Pabot
    # setting in their job's current segment (after its last reset point), made before it
    current = {}
    for d in normal:
        current[d["build"]["job"]] = max(current.get(d["build"]["job"], 0), features.group(d)[2])
    by_scenario, cases, alarms, judged = {}, [], 0, 0
    for doc in sorted(docs, key=build_number):
        truth = _component_of(doc, labelled)
        if features.is_normal(doc, labelled) or truth is None:
            continue
        history = [d for d in normal if features.group(d)[1] == features.group(doc)[1]
                   and features.group(d)[2] == current[d["build"]["job"]]
                   and d["build"]["build_time"] < doc["build"]["build_time"]]
        h, f = health.assess(doc, history), forest.assess(doc, history)
        if h["status"] == "collecting":
            continue
        found = "unusual" in (h["status"], f["status"])
        scenario = (doc["build"].get("fault_injection") or "labelled").split(":")[0]
        s = by_scenario.setdefault(scenario, {"builds": 0, "detected": 0})
        s["builds"] += 1
        s["detected"] += found
        cases.append((rootcause.assess(doc, history), truth))
    for i, doc in enumerate(normal):
        history = [d for d in normal[:i] if features.group(d) == features.group(doc)]
        h, f = health.assess(doc, history), forest.assess(doc, history)
        if h["status"] == "collecting":
            continue
        judged += 1
        alarms += "unusual" in (h["status"], f["status"])
    labelled_builds = sum(s["builds"] for s in by_scenario.values())
    return {
        "uc1": {"labelled_builds": labelled_builds,
                "detection_rate": _ratio(sum(s["detected"] for s in by_scenario.values()), labelled_builds),
                "by_scenario": by_scenario, "normal_builds_judged": judged,
                "false_alarm_rate": _ratio(alarms, judged), "enough": labelled_builds >= MIN_CASES},
        "uc3": {**rootcause.evaluate(cases), "enough": len(cases) >= MIN_CASES},
    }


def changes(docs, labelled):
    """UC2 over one job's normal builds; a reset point counts as found when a change starts at that build."""
    normal = [d for d in sorted(docs, key=build_number) if features.is_normal(d, labelled)]
    if not normal:
        return {}
    job = normal[0]["build"]["job"]
    result = changepoint.assess(normal)
    resets = set(baselines.reset_points(job))
    found = {int(c["since_build"]) for c in result["changes"] if str(c["since_build"]).isdigit()}
    return {"job": job, "builds": len(normal), "changes": [c["text"] for c in result["changes"]],
            "reset_points": len(resets), "reset_points_found": len(resets & found)}


def run_time(docs, labelled):
    groups = {}
    for d in docs:
        if features.is_normal(d, labelled):
            groups.setdefault(features.group(d), []).append(d)
    out = []
    for key, members in sorted(groups.items(), key=lambda kv: str(kv[0])):
        if len(members) > runtime.MIN_BUILDS:
            out.append({"group": {"job": key[0], "parallel_tests": key[1], "segment": key[2]},
                        **runtime.evaluate(members)})
    return out


def triage_scores(docs, labelled):
    items = [i for i in triage.failures(docs) if i["component"]]
    if len(items) < 2:
        return {"labelled_failures": len(items), "enough": False}
    labels, _, _ = triage.cluster(items)
    hits = total = 0
    for i, item in enumerate(items):
        past = [p for j, p in enumerate(items) if j != i and int(p["build"]) < int(item["build"])]
        matched = triage.match([item], past)[0] if past else None
        if matched and matched.get("likely_component"):
            total += 1
            hits += matched["likely_component"] == item["component"]
    return {"labelled_failures": len(items), "clusters": len(set(labels)), "purity": triage.purity(items, labels),
            "matched": total, "match_accuracy": _ratio(hits, total), "enough": len(items) >= MIN_CASES}


def run(docs, baseline_docs=None, mutation_result=None, redundancy_result=None):
    """Every use case's scores over the builds (and, for chaos builds, lab-all's normal builds as baseline)."""
    labelled = baselines.labels()
    everything = list(docs) + [d for d in (baseline_docs or []) if d not in docs]
    jobs = Counter(d["build"]["job"] for d in everything)
    kinds = Counter("chaos" if d["build"].get("fault_injection") else "mutant" if d["build"].get("mutant")
                    else "labelled" if not features.is_normal(d, labelled) else "normal" for d in everything)
    normal = [d for d in everything if features.is_normal(d, labelled)]
    result = {"data": {"builds": len(everything), "jobs": dict(jobs), "kinds": dict(kinds)}}
    result.update(detection(everything, labelled, everything))
    result["uc2"] = changes([d for d in everything if d["build"]["job"] == jobs.most_common(1)[0][0]], labelled) \
        if everything else {}
    tests = flaky.assess(normal)["tests"] if normal else []
    result["uc4"] = {"tests_of_note": len(tests), "verdicts": dict(Counter(t["verdict"] for t in tests)),
                     "tests": [t["text"] for t in tests[:10]]}
    if redundancy_result:
        result["uc5"] = {"removed": redundancy_result["removed"],
                         "rankings": {name: {"average_precision": r["average_precision"],
                                             "in_top_8": (r["at"].get(8) or {}).get("found"),
                                             "positives": r["positives"], "chance": r["chance_precision"],
                                             "target_met": r["target"]["met"]}
                                      for name, r in redundancy_result["results"].items()}}
    if mutation_result:
        cover = mutation_result.get("set_cover") or {}
        result["uc6"] = {"mutants": len(mutation_result.get("mutants") or []), "score": mutation_result.get("score"),
                         "survived": [s["id"] for s in mutation_result.get("survivors", [])],
                         "minimal_suite": len(cover.get("tests") or []), "tests": len(mutation_result.get("tests", [])),
                         "apfd": {k: v for k, v in (mutation_result.get("orders") or {}).items() if k != "order"}}
    result["uc7"] = run_time(everything, labelled)
    result["uc8"] = triage_scores(everything, labelled)
    return result


def model_cards(result):
    """[(MODEL, purpose, evaluation)] for every model: the cards lab-ml-train keeps below ml/models/."""
    from ml import mutation, redundancy
    uc = result.get
    return [
        (health.MODEL, "UC1 build health: is this build normal, and why not (robust z per figure)", uc("uc1")),
        (forest.MODEL, "UC1 all figures together: Isolation Forest with a conformal p-value", uc("uc1")),
        (changepoint.MODEL, "UC2 regression timeline: when a series changed, and the commits then", uc("uc2")),
        (rootcause.MODEL, "UC3 root cause: which component, by personalised PageRank", uc("uc3")),
        (flaky.MODEL, "UC4 flaky tests: Beta-Binomial failure rates with credible intervals", uc("uc4")),
        (redundancy.MODEL, "UC5 redundant tests by what they say (TF-IDF, containment)", uc("uc5")),
        (mutation.MODEL, "UC5 and UC6: kill matrix, set cover, test order (APFD)", uc("uc6")),
        (runtime.MODEL, "UC7 run time: calibrated ranges per test, Pabot simulation, timeouts", uc("uc7")),
        (triage.MODEL, "UC8 triage: failures like earlier ones, new and surging log templates", uc("uc8")),
    ]


def _fmt(value, percent=False):
    if value is None:
        return "not enough data"
    return f"{value:.0%}" if percent else f"{value:g}" if isinstance(value, (int, float)) else str(value)


def markdown(result, generated, commit):
    """The results document: what was measured, on how much, and what can and cannot be claimed yet."""
    d = result["data"]
    out = ["# Stage 3 ML: evaluation results", "",
           f"Generated {generated} from code {commit[:7] if commit else 'unknown'}, advisory only. "
           f"{d['builds']} builds: " + ", ".join(f"{n} {k}" for k, n in sorted(d["kinds"].items())) + "; jobs: "
           + ", ".join(f"{j} ({n})" for j, n in sorted(d["jobs"].items())) + ".",
           f"A result from fewer than {MIN_CASES} cases is shown but not claimed.", ""]
    u1 = result["uc1"]
    out += ["## UC1 build health", "",
            (f"- Detection on labelled builds: {_fmt(u1['detection_rate'], True)} of {u1['labelled_builds']}"
             + ("" if u1["enough"] else " (too few to claim)")) if u1["labelled_builds"]
            else "- Detection: no labelled build could be judged yet (each needs 5 comparable normal builds before it)",
            (f"- False alarms on normal builds: {_fmt(u1['false_alarm_rate'], True)} of {u1['normal_builds_judged']}"
             + ("" if u1["normal_builds_judged"] >= MIN_CASES else " (too few to claim)"))
            if u1["normal_builds_judged"] else "- False alarms: no normal build could be judged yet",
            ""]
    if u1["by_scenario"]:
        out += ["| Fault | Builds | Detected |", "|---|---|---|"]
        out += [f"| {s} | {v['builds']} | {v['detected']} |" for s, v in sorted(u1["by_scenario"].items())]
        out.append("")
    u2 = result.get("uc2") or {}
    if u2:
        out += ["## UC2 changes over time", "",
                f"- Over {u2['builds']} normal builds: {len(u2['changes'])} changes; "
                f"{u2['reset_points_found']} of {u2['reset_points']} reset points in baselines.csv found"]
        out += [f"  - {c}" for c in u2["changes"][:10]]
        out.append("")
    u3 = result["uc3"]
    out += ["## UC3 root cause", "",
            f"- Cases: {u3['cases']}" + ("" if u3["enough"] else " (too few to claim)"),
            f"- PageRank: top-1 {_fmt(u3['pagerank']['top1'], True)}, top-3 {_fmt(u3['pagerank']['top3'], True)}",
            f"- Baseline (largest change): top-1 {_fmt(u3['baseline']['top1'], True)}, "
            f"top-3 {_fmt(u3['baseline']['top3'], True)}",
            f"- In use: {u3['use']}", ""]
    u4 = result["uc4"]
    out += ["## UC4 flaky tests", "", f"- Tests of note: {u4['tests_of_note']} "
            + (f"({', '.join(f'{n} {v}' for v, n in sorted(u4['verdicts'].items()))})" if u4["verdicts"] else "")]
    out += [f"  - {t}" for t in u4["tests"]]
    out.append("")
    if "uc5" in result:
        out += ["## UC5 redundant tests", "",
                "The tests at 3c6e83e^, ranked, against the 8 removed in that review:", "",
                "| Ranking | Average precision | Removed tests in the top 8 |", "|---|---|---|"]
        for name, r in result["uc5"]["rankings"].items():
            out.append(f"| {name} | {r['average_precision']} | {r['in_top_8']} of {r['positives']} |")
        chance = next(iter(result["uc5"]["rankings"].values()), {}).get("chance")
        out += ["", f"Chance would give an average precision of about {chance}. Target (6 of 8 at 50% precision) met: "
                + ("yes" if any(r["target_met"] for r in result["uc5"]["rankings"].values()) else "no"), ""]
    if "uc6" in result:
        m = result["uc6"]
        apfd = m.get("apfd") or {}
        out += ["## UC6 mutation", "",
                f"- Mutants: {m['mutants']}; mutation score {_fmt(m['score'], True)}; survived: "
                f"{', '.join(m['survived']) or 'none'}",
                f"- Smallest suite killing every killed mutant: {m['minimal_suite']} of {m['tests']} tests",
                f"- APFD over {apfd.get('mutants', 0)} mutants: today's order {apfd.get('today')}, random "
                f"{apfd.get('random')}, greedy (each mutant held out) {apfd.get('greedy_held_out')}"
                + (" (too few mutants to claim)" if apfd.get("mutants", 0) < MIN_CASES else ""), ""]
    out += ["## UC7 run time", ""]
    if result["uc7"]:
        out += ["| Group | Predictions | Median error | Last-build error | 80% range held |", "|---|---|---|---|---|"]
        for g in result["uc7"]:
            name = f"{g['group']['job']}, {g['group']['parallel_tests']} processes, from build {g['group']['segment']}"
            out.append(f"| {name} | {g.get('predictions', 0)} | {_fmt(g.get('median_error'), True)} | "
                       f"{_fmt(g.get('baseline_median_error'), True)} | {_fmt(g.get('coverage'), True)} |")
    else:
        out.append(f"- No comparison group has more than {runtime.MIN_BUILDS} normal builds yet.")
    out.append("")
    u8 = result["uc8"]
    out += ["## UC8 failure triage", "", f"- Labelled failures: {u8['labelled_failures']}"
            + ("" if u8.get("enough") else " (too few to claim)")]
    if "purity" in u8:
        out += [f"- Clusters: {u8['clusters']}, purity {_fmt(u8['purity'], True)}",
                f"- Nearest earlier cluster names the right component: {_fmt(u8['match_accuracy'], True)} "
                f"of {u8['matched']}"]
    out += ["", "Claim only what is above with its counts, as lab or portfolio work (design section 24).", ""]
    return "\n".join(out)
