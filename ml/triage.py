"""
UC8, failure triage (design section 13): have we seen this failure before, and what do the logs say?

    failures    every failed test's message, normalised (ids, times, numbers, addresses, paths masked), as TF-IDF
                word vectors, clustered (average linkage, at least SIMILAR alike). A new failure is matched to the
                nearest past cluster: its builds, its tests, the component its labelled builds point at, and any
                cause people recorded in reviews.csv (kind failure, item: the test's Xray key)
    logs        the services' log templates (telemetry build.log_templates, Drain): templates never seen in the
                comparable builds, and templates far more frequent than usual, each with its count

Scored on labelled builds (chaos builds and labels.csv): cluster purity, and how often the nearest past cluster
points at the right component.
"""

import re
import statistics

import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import TfidfVectorizer

from ml import baselines, features

SIMILAR = 0.5
SURGE = 3.0          # a template at least 3x its usual count (and 5 more) is surging
MASKS = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), " uuid "),
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?Z?\b"), " time "),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b|\blocalhost:\d+\b"), " address "),
    (re.compile(r"(?:[A-Za-z]:)?[\\/][\w.\\/-]+"), " path "),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.I), " hex "),
    (re.compile(r"\b\d+(?:\.\d+)?\b"), " num "),
]
MODEL = {"name": "failure-triage-tfidf", "version": "1",
         "settings": {"similar": SIMILAR, "surge": SURGE, "linkage": "average"}}


def normalise(message):
    text = (message or "").lower()
    for pattern, token in MASKS:
        text = pattern.sub(token, text)
    return re.sub(r"\s+", " ", text).strip()


def failures(docs):
    """Every failed test across the builds: [{build, job, key, name, message, text, component}]."""
    labelled = baselines.labels()
    found = []
    for doc in docs:
        b = doc["build"]
        label = labelled.get((b["job"], str(b["build"])), {})
        component = label.get("component")
        if b.get("fault_injection"):
            import chaos
            try:
                component = chaos.component(b["fault_injection"]) or component
            except chaos.FaultError:
                pass
        for t in doc["tests"]:
            if t["status"] == "FAIL":
                found.append({"build": b["build"], "job": b["job"], "key": features.test_key(t), "name": t["test_name"],
                              "message": (t.get("failure") or "")[:500], "text": normalise(t.get("failure")),
                              "component": component})
    return found


def cluster(items, threshold=SIMILAR):
    """Cluster labels for the failure texts (one cluster per text when there are fewer than two)."""
    if len(items) < 2:
        return list(range(len(items))), None, None
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, token_pattern=r"[a-z][a-z_]+")
    try:
        matrix = vectorizer.fit_transform([i["text"] or "empty" for i in items])
    except ValueError:  # no words at all
        return [0] * len(items), None, None
    similarity = (matrix @ matrix.T).toarray()
    distance = np.clip(1 - similarity, 0, None)
    np.fill_diagonal(distance, 0)
    labels = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average",
                                     distance_threshold=1 - threshold).fit_predict(distance)
    return [int(x) for x in labels], vectorizer, matrix


def match(target_items, past_items):
    """For each failure of the target build, the past failures it is most like (at least SIMILAR)."""
    if not target_items:
        return []
    causes = {r["item"]: r for r in baselines.reviews() if r["kind"] == "failure"}
    if not past_items:
        return [{**t, "seen_before": False, "text_out": f"{t['key']} {t['name']}: new failure, never seen before"}
                for t in target_items]
    vectorizer = TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True, token_pattern=r"[a-z][a-z_]+")
    try:
        vectorizer.fit([i["text"] or "empty" for i in past_items + target_items])
    except ValueError:
        return []
    past = vectorizer.transform([i["text"] or "empty" for i in past_items])
    out = []
    for t in target_items:
        sims = (vectorizer.transform([t["text"] or "empty"]) @ past.T).toarray()[0]
        close = [past_items[i] for i in np.argsort(-sims) if sims[i] >= SIMILAR]
        if not close:
            out.append({**t, "seen_before": False, "text_out": f"{t['key']} {t['name']}: new kind of failure"})
            continue
        components = [c["component"] for c in close if c["component"]]
        likely = max(set(components), key=components.count) if components else None
        cause = causes.get(t["key"])
        builds = sorted({c["build"] for c in close}, key=lambda b: int(b) if str(b).isdigit() else 0)
        text = (f"{t['key']} {t['name']}: like {len(close)} earlier failure{'s' if len(close) > 1 else ''} "
                f"(builds {', '.join(builds[-5:])})" + (f", when the cause was {likely}" if likely else "")
                + (f"; recorded cause: {cause['reason']}" if cause else ""))
        out.append({**t, "seen_before": True, "similar": round(float(sims.max()), 3), "builds": builds,
                    "likely_component": likely, "recorded_cause": cause["reason"] if cause else None,
                    "text_out": text})
    return out


def log_changes(target, history):
    """New and surging log templates in the target against its comparable history."""
    now = target["build"].get("log_templates") or {}
    past = [d["build"].get("log_templates") or {} for d in history if d["build"].get("log_templates")]
    if not now or not past:
        return {"status": "no logs" if not now else "collecting", "new": [], "surging": []}
    new, surging = [], []
    for source, counts in now.items():
        for template, count in counts.items():
            seen = [p.get(source, {}).get(template, 0) for p in past]
            usual = statistics.median(seen)
            if not any(seen):
                new.append({"source": source, "template": template, "count": count})
            elif count >= SURGE * max(usual, 1) and count >= usual + 5:
                surging.append({"source": source, "template": template, "count": count, "usual": usual})
    new.sort(key=lambda x: -x["count"])
    surging.sort(key=lambda x: -x["count"] / max(x["usual"], 1))
    return {"status": "compared", "builds": len(past), "new": new[:10], "surging": surging[:10]}


def assess(target, history):
    """UC8 for one build: its failures matched to past ones, and its new or surging log templates."""
    return {"model": MODEL["name"], "version": MODEL["version"],
            "failures": match(failures([target]), failures(history)),
            "logs": log_changes(target, history)}


def purity(items, labels):
    """Share of failures whose cluster's most common component is their own (labelled failures only)."""
    groups = {}
    for item, label in zip(items, labels):
        if item["component"]:
            groups.setdefault(label, []).append(item["component"])
    total = sum(len(g) for g in groups.values())
    if not total:
        return None
    return round(sum(max(g.count(c) for c in set(g)) for g in groups.values()) / total, 3)


def lines(result):
    out = []
    for f in result["failures"]:
        out.append(f"    {f['text_out']}")
    logs = result["logs"]
    for n in logs.get("new", [])[:5]:
        out.append(f"    new in the {n['source']} log ({n['count']}x): {n['template'][:120]}")
    for s in logs.get("surging", [])[:5]:
        out.append(f"    surging in the {s['source']} log: {s['count']}x (usually {s['usual']:g}): {s['template'][:120]}")
    return (["  triage:"] + out) if out else []
