"""
UC3, root-cause ranking: which component made this build unusual? (design section 8)

The lab's dependency graph is written once: the tests call the gRPC server, Kafka and Elasticsearch; the gRPC
server publishes to Kafka; the consumer reads Kafka and writes Elasticsearch; everything runs on the host.
Each component has its own figures (e.g. Elasticsearch: bulk write p95; the host: free memory).

    anomaly     per figure, how far it is from usual in its bad direction (robust z-score, UC1's statistics);
                per component, its most anomalous figure
    PageRank    a random walk that starts at the anomalous components and follows their dependencies, more
                often towards the more anomalous ones (personalised PageRank, as in microservice root-cause
                research such as MicroRCA): the walk gathers at the dependency behind the symptoms
    baseline    the component whose figure moved most. PageRank must beat it on the chaos benchmark (top-1,
                top-3), or the results say so and the baseline is what the insights show

The tests themselves ("runner") are where symptoms appear, never a root cause.
"""

import numpy as np

from ml import features
from ml.health import robust

COMPONENTS = ["runner", "grpc", "kafka", "consumer", "elasticsearch", "host"]
# who depends on whom: an edge u -> v means u needs v
DEPENDS = {"runner": ["grpc", "kafka", "elasticsearch", "host"], "grpc": ["kafka", "host"],
           "kafka": ["host"], "consumer": ["kafka", "elasticsearch", "host"], "elasticsearch": ["host"],
           "host": []}
DAMPING = 0.85
MODEL = {"name": "root-cause-personalised-pagerank", "version": "1",
         "settings": {"damping": DAMPING, "graph": DEPENDS, "anomaly": "robust z, bad direction"}}


def owner(name, suite_of=None):
    """The component a feature belongs to."""
    head, _, tail = name.partition(":")
    if head in ("grpc_p95_s", "grpc_error_share"):
        return "grpc"
    if head == "bulk_p95_s":
        return "elasticsearch"
    if head in ("consumer_lag_max", "not_indexed", "dead_letters", "end_to_end_p95_s") or head.startswith("wait_"):
        return "consumer"
    if head == "free_memory_mb":
        return "host"
    return "runner"


def anomalies(target, history):
    """{feature: z in its bad direction (0 when better than usual)} for the target against its history."""
    past = [features.build_features(d) for d in history]
    scores = {}
    for name, value in features.build_features(target).items():
        values = [f[name] for f in past if name in f]
        if len(values) < 3:
            continue
        _, _, bad, min_spread, _ = features.KINDS[features.kind(name)]
        middle, spread = robust(values, min_spread)
        z = (value - middle) / spread
        scores[name] = max(0.0, z if bad == "up" else -z)
    return scores


def component_scores(scores):
    found = {c: 0.0 for c in COMPONENTS}
    evidence = {c: None for c in COMPONENTS}
    for name, z in scores.items():
        c = owner(name)
        if z > found[c]:
            found[c], evidence[c] = z, name
    return found, evidence


def pagerank(component_anomaly, damping=DAMPING, steps=100):
    """Personalised PageRank over the dependency graph: {component: share}, the root causes highest."""
    n = len(COMPONENTS)
    index = {c: i for i, c in enumerate(COMPONENTS)}
    weight = np.array([component_anomaly[c] for c in COMPONENTS]) + 1e-3
    move = np.zeros((n, n))
    for u, needs in DEPENDS.items():
        # stay a little at u (it may be the cause), else go to a dependency, the more anomalous the likelier
        targets = needs or [u]
        total = sum(weight[index[v]] for v in targets) + weight[index[u]] * 0.5
        for v in targets:
            move[index[u], index[v]] += weight[index[v]] / total
        move[index[u], index[u]] += weight[index[u]] * 0.5 / total
    restart = weight / weight.sum()
    rank = restart.copy()
    for _ in range(steps):
        rank = (1 - damping) * restart + damping * rank @ move
    rank[index["runner"]] = 0.0  # symptoms only
    rank = rank / rank.sum() if rank.sum() else rank
    return {c: float(rank[index[c]]) for c in COMPONENTS}


def assess(target, history):
    """UC3 for one build: components ranked by PageRank and by the baseline, with the figure behind each."""
    if len(history) < 3:
        return {"model": MODEL["name"], "version": MODEL["version"], "status": "collecting", "ranking": [],
                "baseline": []}
    scores = anomalies(target, history)
    by_component, evidence = component_scores(scores)
    ranks = pagerank(by_component)
    candidates = [c for c in COMPONENTS if c != "runner"]
    ranking = sorted(candidates, key=lambda c: -ranks[c])
    baseline = sorted(candidates, key=lambda c: -by_component[c])
    return {"model": MODEL["name"], "version": MODEL["version"], "status": "ranked",
            "ranking": [{"component": c, "score": round(ranks[c], 3), "anomaly": round(by_component[c], 2),
                         "evidence": evidence[c]} for c in ranking],
            "baseline": [{"component": c, "anomaly": round(by_component[c], 2), "evidence": evidence[c]}
                         for c in baseline],
            "text": "; ".join(f"{i}. {c} ({ranks[c]:.2f})" + (f": {features.label(evidence[c])}" if evidence[c] else "")
                              for i, c in enumerate(ranking[:3], 1))}


def evaluate(cases):
    """Top-1 and top-3 accuracy of PageRank and the baseline over labelled cases [(assessment, component)]."""
    def accuracy(key, k):
        hits = sum(1 for a, truth in cases if truth in [r["component"] for r in a[key][:k]])
        return round(hits / len(cases), 3) if cases else None
    result = {"cases": len(cases), "pagerank": {"top1": accuracy("ranking", 1), "top3": accuracy("ranking", 3)},
              "baseline": {"top1": accuracy("baseline", 1), "top3": accuracy("baseline", 3)}}
    result["use"] = ("pagerank" if cases and (result["pagerank"]["top1"], result["pagerank"]["top3"])
                     > (result["baseline"]["top1"], result["baseline"]["top3"]) else "baseline")
    return result
