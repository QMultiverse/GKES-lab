"""
UC1, build health: is this build normal, and if not, why? (design section 6)

Layer 1, robust statistics, from 5 comparable builds: for every feature and every test, the usual value (median)
and the usual spread (MAD, scaled to match a standard deviation). A value is flagged only when it is both far from
usual (a robust z-score of 3.5 or more, in the feature's bad direction) and really different (at least the kind's
smallest difference and ratio, e.g. 2 s and 1.5x for a test). Both together keep noise out.

Layers 2 and 3 (Isolation Forest and its calibrated p-value, from 20 builds) are in ml/forest.py; this module
reports their result next to its own when they have one.

Each flag says why in plain words: "Kafka to indexed p95 22.3x its median (7.803 s; usual 0.35 s)".
"""

import statistics

from ml import features

MIN_BUILDS = 5
Z_LIMIT = 3.5
MAD_TO_SD = 1.4826
MODEL = {"name": "build-health-statistics", "version": "1",
         "settings": {"min_builds": MIN_BUILDS, "z_limit": Z_LIMIT, "kinds": {
             k: {"min_difference": v[0], "ratio": v[1], "bad_direction": v[2], "min_spread": v[3]}
             for k, v in features.KINDS.items()}}}


def robust(values, min_spread):
    """(median, spread): the spread is the scaled MAD, never below min_spread or 5% of the median."""
    middle = statistics.median(values)
    mad = statistics.median(abs(v - middle) for v in values)
    return middle, max(MAD_TO_SD * mad, 0.05 * abs(middle), min_spread)


def _show(value, unit):
    if unit == "MB":
        return f"{value:.0f} MB"
    if unit == "s":
        return f"{value:.3g} s" if value < 10 else f"{value:.1f} s"
    return f"{value:g}"


def judge(name, value, history):
    """A flag for one feature's value against its history, or None when it is normal."""
    kind = features.kind(name)
    min_difference, ratio_limit, bad, min_spread, unit = features.KINDS[kind]
    middle, spread = robust(history, min_spread)
    z = (value - middle) / spread
    difference = value - middle
    if bad == "up":
        real = difference >= min_difference and (middle <= 0 or value / middle >= ratio_limit)
        far = z >= Z_LIMIT
    else:
        real = -difference >= min_difference and (middle > 0 and value / middle <= ratio_limit)
        far = z <= -Z_LIMIT
    if not (real and far):
        return None
    times = value / middle if middle > 0 else None
    shown, usual = _show(value, unit), _show(middle, unit)
    if bad == "up" and times and times >= 1.5:
        text = f"{features.label(name)} {times:.1f}x its median ({shown}; usual {usual})"
    else:
        text = f"{features.label(name)} {shown} (usual {usual})"
    return {"feature": name, "kind": kind, "value": value, "median": round(middle, 4), "spread": round(spread, 4),
            "z": round(z, 2), "ratio": round(times, 2) if times else None, "text": text}


def assess(target, history):
    """
    UC1 for one build. target: its telemetry; history: the comparable builds (features.comparable). Status is
    "collecting" until there are MIN_BUILDS of them, then "unusual" (with flags and the top reasons) or "normal".
    """
    result = {"model": MODEL["name"], "version": MODEL["version"], "comparable_builds": len(history),
              "needed": MIN_BUILDS, "compared_with": [d["build"]["build"] for d in history],
              "flags": [], "tests": [], "reasons": []}
    if len(history) < MIN_BUILDS:
        result["status"] = "collecting"
        result["text"] = f"collecting: {len(history)} of {MIN_BUILDS} comparable builds"
        return result
    past = [features.build_features(d) for d in history]
    for name, value in sorted(features.build_features(target).items()):
        values = [f[name] for f in past if name in f]
        if len(values) >= MIN_BUILDS:
            flag = judge(name, value, values)
            if flag:
                result["flags"].append(flag)
    past_tests = [features.test_times(d) for d in history]
    names = {features.test_key(t): t["test_name"] for t in target["tests"]}
    for key, seconds in sorted(features.test_times(target).items()):
        values = [t[key] for t in past_tests if key in t]
        if len(values) >= MIN_BUILDS:
            flag = judge(f"test_s:{key}", seconds, values)
            if flag:
                if names.get(key) and names[key] not in key:
                    flag["text"] = flag["text"].replace(key, f"{key} {names[key]}", 1)
                result["tests"].append(flag)
    ranked = sorted(result["flags"] + result["tests"], key=lambda f: -abs(f["z"]))
    result["reasons"] = [f["text"] for f in ranked[:3]]
    result["status"] = "unusual" if ranked else "normal"
    result["text"] = ("unusual: " + "; ".join(result["reasons"])) if ranked else \
        f"normal (compared with {len(history)} builds)"
    return result
