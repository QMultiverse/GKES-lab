"""
UC2, regression timeline: when did a series change, and which commits came in then? (design section 7)

Bayesian online change-point detection (Adams and MacKay, 2007) over each series of a job's normal builds: every
test's time, every wait keyword, every service figure. After each build it keeps the probability of each "run
length", how many builds ago the current regime began, with a Normal model of unknown mean and variance
(Normal-Gamma prior) and a constant hazard (a change every HAZARD builds on average, a priori).

A change is reported when the regime that began at one build (give or take one) has at least THRESHOLD
probability, at least MIN_AFTER builds have come since, and the level before and after differs by a real amount
(UC1's smallest difference and ratio for the feature's kind). The commits between the last build before and the
first after come from git log, those touching the series' component first.
"""

import math
import subprocess
from pathlib import Path

import numpy as np
from scipy.special import gammaln

from ml import features
from ml.dataset import build_number

HAZARD = 50
THRESHOLD = 0.8
MIN_AFTER = 2
MIN_BUILDS = 6
ROOT = Path(__file__).resolve().parent.parent
MODEL = {"name": "regression-timeline-bocpd", "version": "1",
         "settings": {"hazard": HAZARD, "threshold": THRESHOLD, "min_after": MIN_AFTER, "min_builds": MIN_BUILDS,
                      "model": "Normal with unknown mean and variance (Normal-Gamma)"}}
# where a series' component lives in the repository, for ranking suspect commits
PATHS = {"grpc": ["grpc-service/server/", "grpc-service/protos/"],
         "consumer": ["kafka-pipeline/consumer-java/"],
         "kafka": ["docker-compose.yml", "security/"],
         "elasticsearch": ["docker-compose.yml", "kafka-pipeline/consumer-java/src/main/resources/"],
         "tests": ["grpc-service/tests/", "grpc-service/keywords/", "grpc-service/client/", "kafka-pipeline/tests/",
                   "kafka-pipeline/keywords/", "kafka-pipeline/libraries/", "elasticsearch-tests/", "end-to-end/"],
         "pipeline": ["run.ps1", "jenkins/", "requirements.txt"]}


def _student_t_logpdf(x, mu, kappa, alpha, beta):
    scale2 = beta * (kappa + 1) / (alpha * kappa)
    nu = 2 * alpha
    return (gammaln((nu + 1) / 2) - gammaln(nu / 2) - 0.5 * np.log(nu * math.pi * scale2)
            - (nu + 1) / 2 * np.log1p((x - mu) ** 2 / (nu * scale2)))


def run_lengths(values, scale, hazard=HAZARD):
    """The run-length posterior after the last value: probs[r] = P(the current regime began r values ago)."""
    x = np.asarray(values, dtype=float)
    mu0, kappa0, alpha0, beta0 = float(np.median(x)), 1.0, 1.0, max(scale, 1e-9) ** 2
    probs = np.array([1.0])
    mu, kappa, alpha, beta = np.array([mu0]), np.array([kappa0]), np.array([alpha0]), np.array([beta0])
    h = 1.0 / hazard
    for value in x:
        predictive = np.exp(_student_t_logpdf(value, mu, kappa, alpha, beta))
        grow = probs * predictive * (1 - h)
        change = float(np.sum(probs * predictive * h))
        probs = np.append(change, grow)
        probs /= probs.sum()
        new_mu = (kappa * mu + value) / (kappa + 1)
        new_beta = beta + kappa * (value - mu) ** 2 / (2 * (kappa + 1))
        mu = np.append(mu0, new_mu)
        kappa = np.append(kappa0, kappa + 1)
        alpha = np.append(alpha0, alpha + 0.5)
        beta = np.append(beta0, new_beta)
    return probs


def detect(values, kind):
    """The change in one series, or None: {index (first value of the new regime), probability, before, after}."""
    if len(values) < MIN_BUILDS:
        return None
    min_difference, ratio, bad, min_spread, _ = features.KINDS[kind]
    x = np.asarray(values, dtype=float)
    scale = max(1.4826 * float(np.median(np.abs(x - np.median(x)))), min_spread, 0.05 * abs(float(np.median(x))))
    probs = run_lengths(x, scale)
    n = len(x)
    # probs[r]: the current regime holds the last r values, so it began at index n - r. The probability of a
    # change is that of the most likely window of 3 neighbouring run lengths; its place, the likeliest inside it
    best = None
    for r in range(MIN_AFTER, n - MIN_AFTER + 1):
        window = range(max(r - 1, MIN_AFTER), min(r + 1, n - MIN_AFTER) + 1)
        p = float(sum(probs[w] for w in window))
        if best is None or p > best[1]:
            best = (n - max(window, key=lambda w: probs[w]), p)
    if best is None or best[1] < THRESHOLD:
        return None
    index = best[0]
    before, after = float(np.median(x[:index])), float(np.median(x[index:]))
    difference = after - before
    real = abs(difference) >= min_difference and (before <= 0 or max(after, before) / max(min(after, before), 1e-9)
                                                  >= ratio)
    if not real:
        return None
    return {"index": index, "probability": round(best[1], 3), "before": round(before, 4), "after": round(after, 4),
            "worse": (difference > 0) == (bad == "up")}


def series(docs):
    """{feature: [(build, value)]} over the builds, in build order: build features and test times."""
    found = {}
    for doc in sorted(docs, key=build_number):
        values = dict(features.build_features(doc))
        values.update({f"test_s:{k}": v for k, v in features.test_times(doc).items()})
        for name, value in values.items():
            found.setdefault(name, []).append((doc["build"]["build"], doc["build"]["commit"], value))
    return found


def component(name, docs=None):
    """The repository component behind a series."""
    head, _, tail = name.partition(":")
    if head.startswith("grpc"):
        return "grpc"
    if head in ("bulk_p95_s",):
        return "elasticsearch"
    if head in ("end_to_end_p95_s", "consumer_lag_max", "dead_letters", "not_indexed") or head.startswith("wait_"):
        return "consumer"
    if head == "free_memory_mb":
        return "host"
    return "tests"


def commits_between(before, after, root=ROOT):
    """[(sha, subject, files)] of the commits after `before` up to `after` (git log), or [] without them."""
    if not before or not after or before == after:
        return []
    try:
        out = subprocess.run(["git", "log", "--format=%x1e%h%x1f%s", "--name-only", f"{before}..{after}"], cwd=root,
                             capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode:
        return []
    found = []
    for block in out.stdout.split("\x1e")[1:]:
        head, _, files = block.partition("\n")
        sha, _, subject = head.partition("\x1f")
        found.append((sha, subject, [f for f in files.splitlines() if f.strip()]))
    return found


def suspects(commits, part):
    """Commits touching the component's paths first."""
    paths = PATHS.get(part, [])
    def touches(c):
        return any(f.startswith(p) for f in c[2] for p in paths)
    return [{"commit": c[0], "subject": c[1], "touches_component": touches(c)}
            for c in sorted(commits, key=lambda c: not touches(c))]


def assess(docs, root=ROOT):
    """UC2 over a job's normal builds (one comparison group): the series that changed, latest change first."""
    found = []
    for name, points in series(docs).items():
        if len(points) < MIN_BUILDS:
            continue
        change = detect([v for _, _, v in points], features.kind(name))
        if not change:
            continue
        first, last_before = points[change["index"]], points[change["index"] - 1]
        part = component(name)
        item = {"feature": name, "label": features.label(name), "since_build": first[0],
                "last_before": last_before[0], **change, "component": part,
                "suspects": suspects(commits_between(last_before[1], first[1], root), part)}
        word = "worse" if change["worse"] else "better"
        item["text"] = (f"{item['label']}: {change['after']:.4g} since build {first[0]} ({change['before']:.4g} "
                        f"before; {change['probability']:.0%} probability; {word})")
        found.append(item)
    found.sort(key=lambda i: (-int(i["since_build"]) if str(i["since_build"]).isdigit() else 0, -i["probability"]))
    return {"model": MODEL["name"], "version": MODEL["version"], "builds": len(docs), "changes": found}
