"""
UC7, run time and timeouts (design section 12).

    per test        how long each test will take, as a range: gradient-boosted quantile regression (10th, 50th
                    and 90th percentiles) on the test's own history (its median and latest time) and the run's
                    setting (Pabot processes, free memory), made honest by conformalized quantile regression
                    (Romano et al., 2019): the range is widened by what the newest builds, held out, needed for
                    80% of them to fall inside
    Pabot           each suite's run simulated for 1, 2, 4 and 8 processes (a free process takes the next test, as
                    Pabot --testlevelsplit does), plus the suite's own setup time measured from real runs; the end
                    to end suite always runs in order; the build takes as long as its slowest suite
    timeouts        each "Wait For ..." keyword's measured delivery times against its timeout: a proposal with its
                    margin, for a person to apply (never changed automatically)

Scored by rolling origin (each build predicted from the builds before it only): median absolute error and how
many tests fell inside their 80% range, against the baseline, "the same as last build".
"""

import math
import statistics

import numpy as np
from sklearn.ensemble import GradientBoostingRegressor

from ml import features
from ml.dataset import build_number

QUANTILES = (0.1, 0.5, 0.9)
COVERAGE = 0.8
MIN_BUILDS = 6           # 4 to train on, 2 to calibrate with, at least
CALIBRATION_SHARE = 0.3
PROCESSES = (1, 2, 4, 8)
ORDERED_SUITES = ("End to end",)   # always one process (their tests depend on each other)
TIMEOUT_MARGIN = 3.0               # proposed timeout: at least 3x the slowest delivery seen
MODEL = {"name": "run-time-quantile-boosting", "version": "1",
         "settings": {"quantiles": QUANTILES, "coverage": COVERAGE, "min_builds": MIN_BUILDS,
                      "calibration": "conformalized quantile regression, newest builds held out",
                      "estimators": 100, "max_depth": 2, "seed": 7}}


def _rows(docs):
    """Training rows: one per (build, passed test) with what was known before that build."""
    rows, seen = [], {}
    for doc in sorted(docs, key=build_number):
        b = doc["build"]
        free = (b.get("host") or {}).get("free_memory_mb")
        for key, seconds in features.test_times(doc).items():
            past = seen.get(key, [])
            if past:
                rows.append({"build": build_number(doc), "key": key, "y": seconds,
                             "x": [math.log1p(statistics.median(past)), math.log1p(past[-1]), len(past),
                                   b.get("parallel_tests") or 1, free if free is not None else np.nan]})
        for key, seconds in features.test_times(doc).items():
            seen.setdefault(key, []).append(seconds)
    return rows, seen


def _features_now(seen, key, parallel, free):
    past = seen[key]
    return [math.log1p(statistics.median(past)), math.log1p(past[-1]), len(past), parallel or 1,
            free if free is not None else np.nan]


def _fill(matrix):
    """Missing values (e.g. no free-memory figure) become their column's median, or 0 when none is known."""
    matrix = np.array(matrix, dtype=float)
    known = ~np.isnan(matrix)
    column_median = np.array([np.median(matrix[known[:, j], j]) if known[:, j].any() else 0.0
                              for j in range(matrix.shape[1])])
    return np.where(known, matrix, column_median)


def fit(docs):
    """The three quantile models and the conformal widening, from a job's normal builds (oldest first)."""
    rows, seen = _rows(docs)
    builds = sorted({r["build"] for r in rows})
    if len(builds) < MIN_BUILDS - 1:
        return None
    cut = builds[-max(2, int(round(CALIBRATION_SHARE * len(builds))))]
    train = [r for r in rows if r["build"] < cut]
    calibrate = [r for r in rows if r["build"] >= cut]
    x_train = _fill([r["x"] for r in train])
    y_train = np.log1p([r["y"] for r in train])
    models = {q: GradientBoostingRegressor(loss="quantile", alpha=q, n_estimators=100, max_depth=2,
                                           learning_rate=0.1, random_state=7).fit(x_train, y_train)
              for q in QUANTILES}
    x_cal = _fill([r["x"] for r in calibrate])
    y_cal = np.log1p([r["y"] for r in calibrate])
    low, high = models[QUANTILES[0]].predict(x_cal), models[QUANTILES[-1]].predict(x_cal)
    scores = np.maximum(low - y_cal, y_cal - high)
    n = len(scores)
    level = min(1.0, math.ceil((n + 1) * COVERAGE) / n)
    widen = float(np.quantile(scores, level, method="higher"))
    return {"models": models, "widen": widen, "seen": seen, "trained_on": len(train), "calibrated_on": n}


def predict(model, keys, parallel=None, free=None):
    """{key: (low, median, high) seconds} for the tests that have a history."""
    known = [k for k in keys if k in model["seen"]]
    if not known:
        return {}
    x = _fill([_features_now(model["seen"], k, parallel, free) for k in known])
    low = model["models"][QUANTILES[0]].predict(x) - model["widen"]
    middle = model["models"][QUANTILES[1]].predict(x)
    high = model["models"][QUANTILES[-1]].predict(x) + model["widen"]
    out = {}
    for k, lo, mid, hi in zip(known, low, middle, high):
        lo, mid, hi = (max(0.0, float(np.expm1(v))) for v in (lo, mid, hi))
        out[k] = (min(lo, mid), mid, max(hi, mid))
    return out


def evaluate(docs):
    """Rolling origin over the builds: median absolute % error and 80% coverage, model against last build."""
    docs = sorted(docs, key=build_number)
    errors, baseline_errors, inside, total = [], [], 0, 0
    for i in range(MIN_BUILDS, len(docs)):
        model = fit(docs[:i])
        if model is None:
            continue
        target = docs[i]
        actual = features.test_times(target)
        free = (target["build"].get("host") or {}).get("free_memory_mb")
        predicted = predict(model, list(actual), target["build"].get("parallel_tests"), free)
        last = features.test_times(docs[i - 1])
        for key, seconds in actual.items():
            if key in predicted and seconds > 0:
                lo, mid, hi = predicted[key]
                errors.append(abs(mid - seconds) / seconds)
                inside += lo <= seconds <= hi
                total += 1
                if key in last:
                    baseline_errors.append(abs(last[key] - seconds) / seconds)
    if not total:
        return {"predictions": 0}
    return {"predictions": total, "builds": len(docs) - MIN_BUILDS,
            "median_error": round(statistics.median(errors), 3),
            "baseline_median_error": round(statistics.median(baseline_errors), 3) if baseline_errors else None,
            "coverage": round(inside / total, 3), "target_coverage": COVERAGE}


def simulate(durations, processes):
    """The time for one suite's tests (in order) on N processes, each free process taking the next test."""
    if processes <= 1:
        return sum(durations)
    finish = [0.0] * processes
    for seconds in durations:
        i = finish.index(min(finish))
        finish[i] += seconds
    return max(finish)


def schedule(doc, estimates=None):
    """
    Build time for 1, 2, 4 and 8 Pabot processes per suite, from a build's tests (or estimates {key: (lo, mid,
    hi)}). Each suite's setup time is what its measured time leaves over its simulated time at the run's own
    setting.
    """
    by_suite = {}
    for t in sorted(doc["tests"], key=lambda t: t.get("started") or ""):
        by_suite.setdefault(t["suite"], []).append(t)
    actual_n = doc["build"].get("parallel_tests") or 1
    suite_elapsed = doc["build"].get("suite_elapsed", {})
    result = {}
    for n in PROCESSES:
        span = {}
        for which, pick in (("low", 0), ("median", 1), ("high", 2)):
            totals = []
            for suite, tests in by_suite.items():
                own = 1 if suite in ORDERED_SUITES else n
                measured = [t["elapsed_s"] for t in tests]
                times = [estimates[features.test_key(t)][pick] if estimates and features.test_key(t) in estimates
                         else t["elapsed_s"] for t in tests]
                setup = max(0.0, suite_elapsed.get(suite, 0.0) -
                            simulate(measured, 1 if suite in ORDERED_SUITES else actual_n))
                totals.append(simulate(times, own) + setup)
            span[which] = round(max(totals), 1) if totals else 0.0
        result[n] = span
    return result


def timeouts(docs, current=None):
    """Per wait keyword: measured delivery times and a proposed timeout. current: {keyword: seconds} if known."""
    current = current or {}
    found = {}
    for doc in docs:
        for w in doc["waits"]:
            if w["status"] == "PASS":
                found.setdefault(w["keyword"], []).append(w["elapsed_s"])
    out = []
    for keyword, seconds in sorted(found.items()):
        seconds = sorted(seconds)
        p95 = float(np.quantile(seconds, 0.95))
        proposal = max(10, int(math.ceil(TIMEOUT_MARGIN * max(seconds) / 5.0) * 5))
        item = {"keyword": keyword, "waits": len(seconds), "median_s": round(statistics.median(seconds), 2),
                "p95_s": round(p95, 2), "max_s": round(max(seconds), 2), "proposed_s": proposal,
                "current_s": current.get(keyword)}
        item["text"] = (f"{keyword}: {len(seconds)} waits, median {item['median_s']} s, 95% within {item['p95_s']} s, "
                        f"slowest {item['max_s']} s; proposed timeout {proposal} s ({TIMEOUT_MARGIN:g}x the slowest)"
                        + (f", now {item['current_s']} s" if item["current_s"] else ""))
        out.append(item)
    return out


def assess(target, history, current_timeouts=None):
    """UC7 for one build: its tests' predicted ranges, the Pabot schedule, and the timeout proposals."""
    model = fit(history)
    result = {"model": MODEL["name"], "version": MODEL["version"], "builds": len(history),
              "timeouts": timeouts(history + [target], current_timeouts)}
    if model is None:
        result.update(status="collecting", text=f"collecting: {len(history)} of {MIN_BUILDS} comparable builds",
                      schedule=schedule(target))
        return result
    b = target["build"]
    estimates = predict(model, [features.test_key(t) for t in target["tests"]], b.get("parallel_tests"),
                        (b.get("host") or {}).get("free_memory_mb"))
    actual = features.test_times(target)
    outside = [{"test": k, "seconds": s, "range": [round(v, 1) for v in estimates[k]]}
               for k, s in actual.items() if k in estimates and not estimates[k][0] <= s <= estimates[k][2]]
    result.update(status="predicted", schedule=schedule(target, estimates), outside=outside,
                  inside=round(1 - len(outside) / max(1, len([k for k in actual if k in estimates])), 3),
                  text=f"{len(outside)} test{'s' if len(outside) != 1 else ''} outside their 80% range")
    return result


def lines(result):
    out = [f"  run time: {result['text']}"]
    s = result.get("schedule", {})
    if s:
        out.append("    Pabot: " + "; ".join(f"{n} process{'es' if int(n) > 1 else ''} {v['median']:.0f} s"
                                             + (f" ({v['low']:.0f} to {v['high']:.0f})" if v['low'] != v['high'] else "")
                                             for n, v in s.items()))
    for o in result.get("outside", [])[:5]:
        out.append(f"    {o['test']}: {o['seconds']:.1f} s, expected {o['range'][0]} to {o['range'][2]} s")
    for t in result.get("timeouts", []):
        out.append(f"    {t['text']}")
    return out
