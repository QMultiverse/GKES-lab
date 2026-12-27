"""
The human side of ML's data, kept in git and reviewed like code (design sections 6 and 17):

    baselines.csv   reset points: from this build on, a job's earlier builds are not comparable (a test's
                    implementation changed, e.g. lab-all 18, when the Kafka tests moved to the Java client)
    labels.csv      incidents labelled by hand: what really happened in a build, and which component it was
                    (e.g. lab-all 21: the PC). Labelled builds are never treated as normal
    reviews.csv     people's decisions on ML's candidates (keep, merge, remove, fix): the ground truth that the
                    next evaluation is measured against. The first 8 rows are the review in commit 3c6e83e
"""

import csv
from pathlib import Path

HERE = Path(__file__).parent
BASELINES = HERE / "baselines.csv"
LABELS = HERE / "labels.csv"
REVIEWS = HERE / "reviews.csv"


def _rows(path):
    if not Path(path).exists():
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return [{k: (v or "").strip() for k, v in row.items()} for row in csv.DictReader(f)]


def reset_points(job, path=BASELINES):
    """The builds of job from which the earlier ones stop being comparable, in order."""
    return sorted(int(r["from_build"]) for r in _rows(path) if r["job"] == job and r["from_build"].isdigit())


def segment(job, build, path=BASELINES):
    """The reset point a build belongs after (0 when there is none): builds compare only within one segment."""
    return max([p for p in reset_points(job, path) if p <= int(build)], default=0)


def labels(path=LABELS):
    """{(job, build): {"label", "component", "note"}}"""
    return {(r["job"], r["build"]): {"label": r["label"], "component": r["component"], "note": r["note"]}
            for r in _rows(path)}


def reviews(path=REVIEWS):
    return _rows(path)


def removed_as_redundant(path=REVIEWS):
    """The Xray keys people removed as redundant: UC5's ground truth."""
    return sorted({r["item"] for r in _rows(path) if r["kind"] == "redundant" and r["decision"] == "remove"})
