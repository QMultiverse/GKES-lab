"""
One build's ML insights: what every use case concluded about it, with the lineage, as JSON (kept as
ml/insights/<job>/<build>.json and archived with the build) and as lines for people (the build log, the Jenkins
description, the Xray Test Execution). Advisory: nothing here changes a build's result.
"""

from datetime import datetime, timezone

from ml import (baselines, changepoint, features, flaky, forest, gaps, health, registry, review, rootcause, runtime,
                triage)
from ml.dataset import build_number

SCHEMA = 1


def for_build(dataset, target=None, xray_tests=None, root=None):
    """The insights for target (a telemetry document; default: the dataset's latest build)."""
    docs = dataset.docs
    if target is None:
        if not docs:
            raise ValueError("the dataset holds no builds")
        target = docs[-1]
    labelled = baselines.labels()
    b = target["build"]
    history = features.comparable(docs, target, labelled)
    normal = [d for d in docs if features.is_normal(d, labelled) and build_number(d) <= build_number(target)]
    if target not in normal and features.is_normal(target, labelled):
        normal.append(target)
    label = labelled.get((b["job"], str(b["build"])))
    statistics = health.assess(target, history)
    together = forest.assess(target, history)
    unusual = "unusual" in (statistics["status"], together["status"])
    timeline = history + ([target] if features.is_normal(target, labelled) else [])
    return {
        "schema": SCHEMA, "advisory": True,
        "job": b["job"], "build": b["build"], "commit": b["commit"],
        "judged_as": ({"job": b["origin_job"], "build": b["origin_build"]} if b.get("origin_job") else None),
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "switched_on": {"fault_injection": b.get("fault_injection"), "mutant": b.get("mutant")},
        "label": label,
        "health": statistics,
        "forest": together,
        "root_cause": rootcause.assess(target, history) if unusual else None,
        "changes": changepoint.assess(timeline),
        "run_time": runtime.assess(target, history, review.current_timeouts()),
        "triage": triage.assess(target, [d for d in docs if build_number(d) < build_number(target)]),
        "flaky": flaky.assess(normal, current={features.test_key(t) for t in target["tests"]}),
        "gaps": gaps.assess(docs, xray_tests, **({"root": root} if root else {})),
        "lineage": registry.lineage(dataset, target, [health.MODEL, forest.MODEL, changepoint.MODEL,
                                                       rootcause.MODEL, runtime.MODEL, triage.MODEL,
                                                       flaky.MODEL]),
    }


def headline(insight):
    """One line: the Jenkins build description and the top of the Xray section."""
    h, f = insight["health"], insight.get("forest") or {}
    if h["status"] == "collecting":
        text = f"ML: {h['text']}"
    elif h["status"] == "unusual":
        text = f"ML: unusual: {'; '.join(h['reasons'][:2])}"
    elif f.get("status") == "unusual":
        text = f"ML: unusual together (p = {f['p_value']:.3f}): " + "; ".join(r["text"] for r in f["reasons"][:2])
    else:
        text = f"ML: normal, compared with {h['comparable_builds']} builds"
    cause = insight.get("root_cause")
    if cause and cause.get("ranking"):
        text += f"; likely {cause['ranking'][0]['component']}"
    worrying = [t for t in insight["flaky"]["tests"] if t["verdict"] in ("broken", "failing", "flaky")]
    if worrying:
        text += f"; {len(worrying)} flaky or broken test{'s' if len(worrying) > 1 else ''}"
    return text


def lines(insight):
    """The insights for people, a few lines per use case."""
    h = insight["health"]
    origin = insight.get("judged_as")
    if origin and origin["job"] == "local":
        out = [f"ML insights for a local run ({insight['commit'][:7]}), judged as {insight['job']}'s next build, "
               "advisory only"]
    elif origin:
        out = [f"ML insights for {origin['job']} #{origin['build']} ({insight['commit'][:7]}), judged against "
               f"{insight['job']}'s builds, advisory only"]
    else:
        out = [f"ML insights for {insight['job']} #{insight['build']} ({insight['commit'][:7]}), advisory only"]
    switched = {k: v for k, v in insight["switched_on"].items() if v}
    if switched:
        out.append("  switched on: " + ", ".join(f"{k} {v}" for k, v in switched.items())
                   + " (a labelled build, never a baseline)")
    if insight["label"]:
        out.append(f"  labelled {insight['label']['label']} ({insight['label']['component']}): {insight['label']['note']}")
    out.append(f"  build health: {h['text']}")
    for f in h["flags"] + h["tests"]:
        if f["text"] not in h["reasons"]:
            out.append(f"    also: {f['text']}")
    together = insight.get("forest") or {}
    if together:
        out.append(f"  all figures together (Isolation Forest): {together['text']}")
        out += [f"    {r['text']}" for r in together.get("reasons", [])]
    cause = insight.get("root_cause")
    if cause and cause.get("ranking"):
        out.append(f"  likely cause: {cause['text']}")
    changes = (insight.get("changes") or {}).get("changes", [])
    if changes:
        out.append(f"  changes over time: {len(changes)}")
        for c in changes[:5]:
            who = ", ".join(s["commit"] + (" (touches it)" if s["touches_component"] else "")
                            for s in c["suspects"][:3])
            out.append(f"    {c['text']}" + (f"; commits: {who}" if who else ""))
    if insight.get("run_time"):
        out += runtime.lines(insight["run_time"])
    if insight.get("triage"):
        out += triage.lines(insight["triage"])
    tests = insight["flaky"]["tests"]
    out.append(f"  flaky tests: {len(tests)} of note over {insight['flaky']['builds']} builds" if tests
               else f"  flaky tests: none over {insight['flaky']['builds']} builds")
    out += [f"    {t['text']}" for t in tests[:8]]
    out.append("  coverage and traceability:")
    out += [f"    {line}" for line in gaps.lines(insight["gaps"])]
    lin = insight["lineage"]
    out.append(f"  lineage: dataset {lin['dataset']['snapshot'][:12]} ({lin['dataset']['builds']} builds), "
               + ", ".join(f"{m['name']} v{m['version']}" for m in lin["models"])
               + (f", code {lin['code_commit'][:7]}" if lin["code_commit"] else ""))
    return out
