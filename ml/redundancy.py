"""
UC5, redundant tests, signal 1: what the tests say (design section 10). Signal 2, what the tests do (the mutation
kill matrix), joins it in phase 3d.

Each Robot test becomes text, read with Robot Framework's own parser: its name, documentation and tags (the name
and documentation count twice: they say what the test is for), the keywords it calls with their literal
arguments, and one level into the lab's own keywords (so "Search Employees By Department" brings the steps it
runs). The text becomes a TF-IDF vector (words and word pairs, rare words weigh more); two tests are similar when
their vectors point the same way (cosine similarity, 0 to 1).

    similarity      cosine of the two tests' vectors: how much they say the same thing
    containment     how much of test A's vocabulary (weighted by rarity) is also in test B: A is the narrower
                    test when more of A is in B than of B in A. Review removes one test of a pair, so the
                    candidate is the narrower one
    clusters        agglomerative clustering (average linkage) of tests at least SIMILAR alike: groups to review

Candidates are evidence for a person, never an automatic cut. Pairs a person has kept (reviews.csv, decision
keep) are not proposed again.

Evaluation (python -m ml redundant --at 3c6e83e^ --score): the 64 tests before review, scored against the 8
that review removed, for three rankings set before the experiment: directional (similarity weighted by which of
the pair is narrower), similarity alone, and the baseline to beat, word overlap of the test names alone.
"""

import io
import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from robot.api import TestSuiteBuilder
from robot.running.builder import ResourceFileBuilder
from sklearn.cluster import AgglomerativeClustering
from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS, TfidfVectorizer

from ml import baselines
from telemetry.contract import xray_key_pattern

ROOT = Path(__file__).resolve().parent.parent
SUITES = {"gRPC service": "grpc-service/tests", "Elasticsearch": "elasticsearch-tests/tests",
          "Kafka pipeline": "kafka-pipeline/tests", "End to end": "end-to-end/tests"}
FOLDERS = ["grpc-service/tests", "grpc-service/keywords", "elasticsearch-tests/tests", "elasticsearch-tests/keywords",
           "kafka-pipeline/tests", "kafka-pipeline/keywords", "end-to-end/tests"]
SIMILAR = 0.5        # a candidate pair, and the clustering threshold
PURPOSE_WEIGHT = 2   # name and documentation count twice
MODEL = {"name": "redundancy-text-tfidf", "version": "1",
         "settings": {"similar": SIMILAR, "purpose_weight": PURPOSE_WEIGHT, "ngrams": [1, 2], "sublinear_tf": True,
                      "linkage": "average", "keyword_expansion": "one level"}}
# Robot's own keywords that say nothing about what a test is for
PLUMBING = {"log", "set variable", "set test variable", "set suite variable", "get length", "should be true",
            "should be equal", "should be equal as strings", "should be equal as integers", "should not be empty",
            "evaluate", "sleep", "fail", "log to console", "should contain", "length should be",
            "dictionary should contain key", "list should contain value", "convert to integer", "catenate"}
STOP = ENGLISH_STOP_WORDS | {"tc", "msg", "expected", "verify", "test", "tests", "least"}


@dataclass
class RobotTest:
    key: str
    suite: str
    name: str
    documentation: str
    tags: list
    steps: list = field(default_factory=list)      # keyword names called by the test
    expanded: list = field(default_factory=list)   # steps of the lab keywords it calls, one level down
    arguments: list = field(default_factory=list)  # literal arguments

    def text_parts(self):
        purpose = " ".join([re.sub(r"^TC\d+:\s*", "", self.name), self.documentation] + self.tags)
        return [purpose] * PURPOSE_WEIGHT + [" ".join(self.steps), " ".join(self.expanded), " ".join(self.arguments)]


def words(text):
    """Lower-case words: camelCase and snake_case split, numbers, single letters and stop words dropped."""
    text = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) > 1 and not w.isdigit() and w not in STOP]


def analyse(text):
    tokens = words(text)
    return tokens + [f"{a} {b}" for a, b in zip(tokens, tokens[1:])]


def _norm(name):
    return re.sub(r"[\s_]+", " ", name.strip().lower())


def _calls(body):
    """Every keyword call in a body, inside IF, FOR, TRY and the rest too."""
    for item in body:
        if getattr(item, "type", None) == "KEYWORD":
            if getattr(item, "name", None):
                yield item
        elif hasattr(item, "body"):
            yield from _calls(item.body)


def _literal(argument):
    argument = str(argument)
    argument = re.sub(r"^msg=", "", argument)
    return re.sub(r"[$@&%]\{[^}]*\}", " ", argument)


def _keywords(suite):
    """{normalised name: [keyword names it calls]} for the suite's own keywords and its resource files."""
    found = {}
    resources = [suite.resource]
    for imported in suite.resource.imports:
        if imported.type == "RESOURCE":
            path = Path(suite.source).parent / imported.name
            if path.exists():
                resources.append(ResourceFileBuilder(process_curdir=False).build(str(path)))
    for resource in resources:
        for kw in resource.keywords:
            found[_norm(kw.name)] = [c.name for c in _calls(kw.body)]
    return found


def robot_tests(root=ROOT):
    """Every Robot test under root, as RobotTest."""
    key_pattern, tests = xray_key_pattern(), []
    for suite_name, folder in SUITES.items():
        path = Path(root) / folder
        if not path.exists():
            continue
        top = TestSuiteBuilder(process_curdir=False).build(str(path))
        for suite in [top] + list(_all_suites(top)):
            if not suite.tests:
                continue
            lab = _keywords(suite)
            for t in suite.tests:
                tags = [str(x) for x in t.tags]
                keys = [x for x in tags if key_pattern.match(x)]
                calls = list(_calls(t.body))
                steps = [c.name for c in calls if _norm(c.name) not in PLUMBING]
                expanded = [s for c in calls for s in lab.get(_norm(c.name), []) if _norm(s) not in PLUMBING]
                arguments = [_literal(a) for c in calls for a in c.args]
                tests.append(RobotTest(keys[0] if keys else f"{suite_name}/{t.name}", suite_name, t.name,
                                       str(t.doc), [x for x in tags if x not in keys], steps, expanded, arguments))
    return tests


def _all_suites(suite):
    for child in suite.suites:
        yield child
        yield from _all_suites(child)


def tests_at(revision, root=ROOT):
    """The Robot tests as they were at a git revision (e.g. 3c6e83e^), read from git without touching the tree."""
    archive = subprocess.run(["git", "archive", "--format=tar", revision] + FOLDERS, cwd=root,
                             capture_output=True, timeout=60)
    if archive.returncode:
        raise ValueError(f"git archive {revision}: {archive.stderr.decode(errors='replace').strip()}")
    with tempfile.TemporaryDirectory() as folder:
        with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
            tar.extractall(folder, filter="data")
        return robot_tests(folder)


def analysis(tests):
    """Similarity and containment between every pair of tests."""
    vectorizer = TfidfVectorizer(analyzer=analyse, sublinear_tf=True, norm="l2")
    matrix = vectorizer.fit_transform([" ".join(t.text_parts()) for t in tests])
    similarity = (matrix @ matrix.T).toarray()
    np.fill_diagonal(similarity, 0.0)
    idf = dict(zip(vectorizer.get_feature_names_out(), vectorizer.idf_))
    vocab = [set(analyse(" ".join(t.text_parts()))) for t in tests]
    weight = [sum(idf.get(w, 0) for w in v) or 1.0 for v in vocab]
    n = len(tests)
    containment = np.zeros((n, n))
    for a in range(n):
        for b in range(n):
            if a != b:
                containment[a, b] = sum(idf.get(w, 0) for w in vocab[a] & vocab[b]) / weight[a]
    return similarity, containment


def directional(similarity, containment):
    """Similarity, reduced for the broader test of a pair: of two alike tests, the narrower one is the candidate."""
    narrower = np.where(containment + containment.T > 0,
                        containment / np.maximum(np.maximum(containment, containment.T), 1e-9), 0)
    return similarity * narrower


def name_overlap(tests):
    """The baseline: Jaccard overlap of the words of two tests' names."""
    names = [set(words(re.sub(r"^TC\d+:\s*", "", t.name))) for t in tests]
    n = len(tests)
    overlap = np.zeros((n, n))
    for a in range(n):
        for b in range(n):
            if a != b and names[a] | names[b]:
                overlap[a, b] = len(names[a] & names[b]) / len(names[a] | names[b])
    return overlap


def clusters(tests, similarity, threshold=SIMILAR):
    """Groups of tests at least threshold alike (average linkage), largest first."""
    if len(tests) < 2:
        return []
    distance = 1 - similarity
    np.fill_diagonal(distance, 0)
    labels = AgglomerativeClustering(n_clusters=None, metric="precomputed", linkage="average",
                                     distance_threshold=1 - threshold).fit_predict(distance)
    groups = {}
    for test, label in zip(tests, labels):
        groups.setdefault(label, []).append(test.key)
    return sorted((g for g in groups.values() if len(g) > 1), key=len, reverse=True)


def kept_pairs(reviews=None):
    reviews = baselines.reviews() if reviews is None else reviews
    return {frozenset((r["item"], r["partner"])) for r in reviews
            if r["kind"] == "redundant" and r["decision"] == "keep" and r["partner"]}


def candidates(tests, threshold=SIMILAR, reviews=None):
    """Pairs at least threshold alike that nobody has kept, most alike first, the narrower test named first."""
    similarity, containment = analysis(tests)
    kept, found = kept_pairs(reviews), []
    for a in range(len(tests)):
        for b in range(a + 1, len(tests)):
            if similarity[a, b] < threshold:
                continue
            narrow, broad = (a, b) if containment[a, b] >= containment[b, a] else (b, a)
            if frozenset((tests[narrow].key, tests[broad].key)) in kept:
                continue
            found.append({"candidate": tests[narrow].key, "candidate_name": tests[narrow].name,
                          "partner": tests[broad].key, "partner_name": tests[broad].name,
                          "similarity": round(float(similarity[a, b]), 3),
                          "contained": round(float(containment[narrow, broad]), 3),
                          "shared": _shared(tests[narrow], tests[broad])})
    found.sort(key=lambda c: -c["similarity"])
    return {"model": MODEL["name"], "version": MODEL["version"], "tests": len(tests), "pairs": found,
            "clusters": clusters(tests, similarity, threshold)}


def _shared(a, b, top=6):
    common = [w for w in dict.fromkeys(words(" ".join(a.text_parts()))) if w in set(words(" ".join(b.text_parts())))]
    return common[:top]


def ranking(tests, scores):
    """Tests by their highest score against any other test, highest first: [(key, score, partner key)]."""
    best = scores.argmax(axis=1)
    order = sorted(range(len(tests)), key=lambda i: (-scores[i, best[i]], tests[i].key))
    return [(tests[i].key, round(float(scores[i, best[i]]), 3), tests[best[i]].key) for i in order]


def evaluate(ranked, removed, target_recall=6, target_precision=0.5):
    """Precision and recall down a ranking, average precision, and the design's target (6 of 8 at 50%)."""
    removed = set(removed)
    hits, curve, precisions = 0, [], []
    for k, (key, score, _) in enumerate(ranked, 1):
        if key in removed:
            hits += 1
            precisions.append(hits / k)
        curve.append({"k": k, "score": score, "found": hits, "precision": round(hits / k, 3),
                      "recall": round(hits / len(removed), 3)})
    at = {k: curve[k - 1] for k in (5, 8, 10, 16) if k <= len(curve)}
    met = next((c for c in curve if c["found"] >= target_recall and c["precision"] >= target_precision), None)
    return {"positives": len(removed), "tests": len(ranked),
            "average_precision": round(sum(precisions) / len(removed), 3) if removed else None,
            "at": at, "target": {"recall": target_recall, "precision": target_precision, "met": bool(met),
                                 "where": met}, "curve": curve,
            "found_in_top": {key: k for k, (key, _, _) in enumerate(ranked, 1) if key in removed},
            "chance_precision": round(len(removed) / len(ranked), 3) if ranked else None}


def score_review(tests, removed=None):
    """UC5's text evaluation on tests from before a review: the three rankings against what review removed."""
    removed = baselines.removed_as_redundant() if removed is None else removed
    present = [k for k in removed if k in {t.key for t in tests}]
    similarity, containment = analysis(tests)
    rankings = {"directional": directional(similarity, containment), "similarity": similarity,
                "name overlap (baseline)": name_overlap(tests)}
    return {"model": MODEL["name"], "version": MODEL["version"], "removed": present,
            "results": {name: {**evaluate(ranking(tests, s), present), "top": ranking(tests, s)[:12]}
                        for name, s in rankings.items()}}


def lines_candidates(result, names=True):
    out = [f"Redundancy by text: {len(result['pairs'])} pair{'s' if len(result['pairs']) != 1 else ''} at least "
           f"{SIMILAR:.0%} alike among {result['tests']} tests (advisory: for review, never an automatic cut)"]
    for p in result["pairs"][:15]:
        who = f"{p['candidate']} {p['candidate_name']}" if names else p["candidate"]
        partner = f"{p['partner']} {p['partner_name']}" if names else p["partner"]
        out.append(f"  {p['similarity']:.2f}  {who}  ~  {partner}  ({p['contained']:.0%} of it is in the other; "
                   f"shared: {', '.join(p['shared'])})")
    if result["clusters"]:
        out.append("  clusters: " + "; ".join(", ".join(c) for c in result["clusters"][:6]))
    return out


def lines_score(result):
    out = [f"Redundancy by text, scored against the {len(result['removed'])} tests review removed "
           f"({', '.join(result['removed'])})"]
    for name, r in result["results"].items():
        at8 = r["at"].get(8, {})
        target = (f"target met at top {r['target']['where']['k']}" if r["target"]["met"]
                  else "target (6 of 8 at 50% precision) not met")
        out.append(f"  {name:<24} average precision {r['average_precision']:.2f}; top 8: {at8.get('found', 0)} of "
                   f"{r['positives']} (precision {at8.get('precision', 0):.0%}); {target}")
        out.append(f"  {'':<24} removed tests ranked: "
                   + ", ".join(f"{k} #{v}" for k, v in sorted(r["found_in_top"].items(), key=lambda x: x[1])))
    chance = next(iter(result["results"].values()))["chance_precision"]
    out.append(f"  chance: precision {chance:.0%} (8 positives is a small sample: one test moves recall by 12.5 points)")
    return out
