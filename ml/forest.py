"""
UC1 build health, layers 2 and 3 (design section 6): builds where several figures are each a little off.

Layer 2, Isolation Forest, from 20 comparable builds (the last 50 at most): every build's features, robustly
scaled (median and MAD per feature), go into a forest of random splits; a build that random splits isolate
quickly is unusual. Fixed seed, so the same data always gives the same answer.

Layer 3, conformal calibration: the forest's score becomes a p-value, the share of normal builds that look at
least this unusual. Each history build is scored by a forest fitted without it (leave one out), so the p-value
is honest: p = (1 + normal builds scoring at least as high) / (n + 1). The alarm is a chosen false-alarm rate
(ALPHA, 5%): on normal builds it goes off about 1 time in 20. With n builds the smallest possible p is 1/(n+1),
so 20 builds can just reach 5%.

The explanation is the three features furthest from their usual value, in the feature's bad direction.
"""

import numpy as np
from sklearn.ensemble import IsolationForest

from ml import features

MIN_BUILDS = 20
WINDOW = 50
ALPHA = 0.05
TREES = 100
SEED = 7
COVERAGE = 0.8      # a feature is used when at least this share of the history builds has it
MAD_TO_SD = 1.4826
MODEL = {"name": "build-health-isolation-forest", "version": "1",
         "settings": {"min_builds": MIN_BUILDS, "window": WINDOW, "alpha": ALPHA, "trees": TREES, "seed": SEED,
                      "calibration": "leave-one-out conformal", "feature_coverage": COVERAGE}}


def _columns(rows):
    names = sorted({k for r in rows for k in r})
    return [n for n in names if sum(n in r for r in rows) >= COVERAGE * len(rows)]


def _scale(matrix):
    middle = np.nanmedian(matrix, axis=0)
    spread = MAD_TO_SD * np.nanmedian(np.abs(matrix - middle), axis=0)
    spread = np.where(spread > 0, spread, np.maximum(np.abs(middle) * 0.05, 1e-6))
    return middle, spread


def _matrix(rows, columns):
    return np.array([[r.get(c, np.nan) for c in columns] for r in rows], dtype=float)


def _fill(matrix, middle):
    return np.where(np.isnan(matrix), middle, matrix)


def _score(train, target):
    """The forest's anomaly score of target (higher: more unusual), fitted on train."""
    forest = IsolationForest(n_estimators=TREES, random_state=SEED).fit(train)
    return float(-forest.score_samples(target.reshape(1, -1))[0])


def assess(target, history):
    """Layers 2 and 3 for one build against its comparable history (oldest first)."""
    history = history[-WINDOW:]
    result = {"model": MODEL["name"], "version": MODEL["version"], "builds": len(history), "needed": MIN_BUILDS}
    if len(history) < MIN_BUILDS:
        result.update(status="collecting", text=f"collecting: {len(history)} of {MIN_BUILDS} comparable builds")
        return result
    rows = [features.build_features(d) for d in history]
    columns = _columns(rows)
    raw = _matrix(rows, columns)
    middle, spread = _scale(raw)
    scaled = (_fill(raw, middle) - middle) / spread
    target_raw = _matrix([features.build_features(target)], columns)[0]
    target_scaled = (_fill(target_raw.reshape(1, -1), middle)[0] - middle) / spread
    held_out = [_score(np.delete(scaled, i, axis=0), scaled[i]) for i in range(len(scaled))]
    score = _score(scaled, target_scaled)
    p_value = (1 + sum(s >= score for s in held_out)) / (len(held_out) + 1)
    reasons = []
    for i in np.argsort(-np.abs(target_scaled)):
        name, z = columns[i], float(target_scaled[i])
        bad = features.KINDS[features.kind(name)][2]
        if (z > 0) == (bad == "up") and abs(z) >= 2:
            reasons.append({"feature": name, "z": round(z, 2), "value": float(target_raw[i]),
                            "median": round(float(middle[i]), 4),
                            "text": f"{features.label(name)} {float(target_raw[i]):.4g} (usual {float(middle[i]):.4g})"})
        if len(reasons) == 3:
            break
    alarm = p_value <= ALPHA
    result.update(status="unusual" if alarm else "normal", score=round(score, 4), p_value=round(p_value, 4),
                  features=len(columns), alpha=ALPHA, reasons=reasons,
                  text=(f"unusual together: p = {p_value:.3f} (fewer than {p_value:.0%} of normal builds look this "
                        f"unusual)" if alarm else f"normal together: p = {p_value:.2f}"))
    return result
