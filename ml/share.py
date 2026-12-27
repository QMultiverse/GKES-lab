"""
Sharing one build's ML insights (design section 18), from the insights JSON:

    html        a page for the Jenkins build (archived next to the JSON): the headline and every use case
    xray        the "ML insights" section for the Xray Test Execution, as Atlassian document format (a Jira
                comment, added by python -m xray_publisher ml-insights; Jenkins only)
    metrics     gauges for Grafana's ML Insights dashboard, pushed to Pushgateway in a group of their own
                (job, source="ml"), so they never replace the build's telemetry:

    lab_ml_build_info{build, commit, verdict}         1
    lab_ml_health_unusual                             1 when the statistics flag the build, else 0
    lab_ml_anomaly_score                              the Isolation Forest score (once there are 20 builds)
    lab_ml_anomaly_p_value                            its conformal p-value
    lab_ml_flagged_test{test, reason}                 the test's robust z
    lab_ml_root_cause{component}                      its PageRank score (unusual builds only)
    lab_ml_changepoints                               changes over time found
    lab_ml_flaky_rate{test, verdict}                  the posterior failure rate of each test of note
    lab_ml_runtime_seconds{processes, which}          predicted build time (low, median, high) per Pabot setting
    lab_ml_runtime_outside                            tests outside their 80% range
    lab_ml_new_log_templates                          new log templates
    lab_ml_triage_seen_before{seen}                   failures like earlier ones, and new ones
"""

import html as escape_html

from ml import insights as insight_text

GROUP = {"source": "ml"}


def verdict(insight):
    h, f = insight["health"]["status"], (insight.get("forest") or {}).get("status")
    if "unusual" in (h, f):
        return "unusual"
    return "collecting" if h == "collecting" else "normal"


def registry_for(insight):
    from prometheus_client import CollectorRegistry, Gauge
    registry = CollectorRegistry()
    Gauge("lab_ml_build_info", "The build these ML figures belong to", ["build", "commit", "verdict"],
          registry=registry).labels(str(insight["build"]), insight["commit"][:7], verdict(insight)).set(1)
    h = insight["health"]
    Gauge("lab_ml_health_unusual", "1 when the build statistics flag the build", registry=registry) \
        .set(1 if h["status"] == "unusual" else 0)
    together = insight.get("forest") or {}
    if together.get("score") is not None:
        Gauge("lab_ml_anomaly_score", "Isolation Forest anomaly score", registry=registry).set(together["score"])
        Gauge("lab_ml_anomaly_p_value", "Conformal p-value of the anomaly score", registry=registry) \
            .set(together["p_value"])
    flagged = Gauge("lab_ml_flagged_test", "Robust z of each flagged test", ["test", "reason"], registry=registry)
    for t in h.get("tests", []):
        flagged.labels(t.get("feature", "?"), t["text"][:120]).set(t["z"])
    cause = insight.get("root_cause") or {}
    if cause.get("ranking"):
        g = Gauge("lab_ml_root_cause", "PageRank score of each component", ["component"], registry=registry)
        for c in cause["ranking"]:
            g.labels(c["component"]).set(c["score"])
    Gauge("lab_ml_changepoints", "Changes over time found", registry=registry) \
        .set(len((insight.get("changes") or {}).get("changes", [])))
    rates = Gauge("lab_ml_flaky_rate", "Posterior failure rate of each test of note", ["test", "verdict"],
                  registry=registry)
    for t in insight["flaky"]["tests"]:
        rates.labels(t["test"], t["verdict"]).set(t["rate"])
    run_time = insight.get("run_time") or {}
    if run_time.get("schedule"):
        g = Gauge("lab_ml_runtime_seconds", "Predicted build time per Pabot setting", ["processes", "which"],
                  registry=registry)
        for n, span in run_time["schedule"].items():
            for which, seconds in span.items():
                g.labels(str(n), which).set(seconds)
    Gauge("lab_ml_runtime_outside", "Tests outside their 80% range", registry=registry) \
        .set(len(run_time.get("outside", [])))
    triage = insight.get("triage") or {}
    Gauge("lab_ml_new_log_templates", "New log templates", registry=registry) \
        .set(len((triage.get("logs") or {}).get("new", [])))
    seen = Gauge("lab_ml_triage_seen_before", "Failures like earlier ones, and new ones", ["seen"], registry=registry)
    failures = triage.get("failures", [])
    seen.labels("yes").set(sum(1 for f in failures if f.get("seen_before")))
    seen.labels("no").set(sum(1 for f in failures if not f.get("seen_before")))
    return registry


def push(insight, gateway=None, send=None):
    """Pushes the ML gauges to Pushgateway under (job, source=ml). Raises OSError when it does not answer."""
    from prometheus_client import push_to_gateway
    from telemetry import push as telemetry_push
    gateway = gateway or telemetry_push.url()
    job = insight["job"] or "local"
    (send or push_to_gateway)(gateway, job=job, grouping_key=GROUP, registry=registry_for(insight), timeout=10)
    return gateway, job


def html(insight):
    """A self-contained page: the headline, then the lines of every use case."""
    title = f"ML insights: {insight['job']} #{insight['build']}"
    body = "\n".join(f"<div class=\"l{min(4, (len(line) - len(line.lstrip(' '))) // 2)}\">"
                     f"{escape_html.escape(line.strip())}</div>" for line in insight_text.lines(insight))
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>{escape_html.escape(title)}</title>
<style>
body {{ font: 14px/1.5 system-ui, sans-serif; margin: 2rem auto; max-width: 70rem; padding: 0 1rem; color: #1f2328; }}
h1 {{ font-size: 1.3rem; }} .headline {{ padding: .6rem .8rem; border-left: 4px solid #8250df; background: #f6f8fa; }}
.l0 {{ font-weight: 600; margin-top: 1rem; }} .l1 {{ margin: .6rem 0 0 1rem; font-weight: 600; }}
.l2, .l3, .l4 {{ margin-left: 2.2rem; color: #424a53; }} footer {{ margin-top: 2rem; color: #6e7781; font-size: 12px; }}
</style></head><body>
<h1>{escape_html.escape(title)}</h1>
<p class="headline">{escape_html.escape(insight_text.headline(insight))}</p>
{body}
<footer>Advisory only: nothing here changes the build's result. Generated {escape_html.escape(insight['generated'])}.</footer>
</body></html>
"""


def _text(value):
    return {"type": "text", "text": value}


def xray(insight, build_url=None):
    """The Test Execution's "ML insights" section, in Atlassian document format (a Jira comment body)."""
    lines = insight_text.lines(insight)[1:]
    content = [{"type": "heading", "attrs": {"level": 3}, "content": [_text("ML insights")]},
               {"type": "paragraph", "content": [{"type": "text", "text": insight_text.headline(insight),
                                                  "marks": [{"type": "strong"}]}]}]
    items = []
    for line in lines:
        depth = len(line) - len(line.lstrip(" "))
        if depth <= 2 or not items:
            items.append({"type": "listItem", "content": [{"type": "paragraph", "content": [_text(line.strip())]}]})
        else:
            item = items[-1]["content"]
            if len(item) == 1:
                item.append({"type": "bulletList", "content": []})
            item[1]["content"].append({"type": "listItem",
                                       "content": [{"type": "paragraph", "content": [_text(line.strip())]}]})
    if items:
        content.append({"type": "bulletList", "content": items})
    tail = "Advisory only: the build's result is the tests'."
    if build_url:
        tail += f" Full report: {build_url.rstrip('/')}/artifact/results/{insight.get('suite', 'all')}/ml-insights.html"
    content.append({"type": "paragraph", "content": [{"type": "text", "text": tail, "marks": [{"type": "em"}]}]})
    return {"type": "doc", "version": 1, "content": content}
