"""
The review list (design sections 17 and 18): what ML asks a person to decide, in one place. Nothing is changed
automatically: a decision (keep, merge, remove, fix, apply) goes into ml/reviews.csv, where it becomes ground
truth (a pair marked keep is never proposed again; a removal is what UC5 is scored on).

    flaky       UC4   tests flaky, failing or broken over the normal builds
    redundant   UC5   test pairs that say the same (text), and pairs that kill the same mutants
    low-value   UC6   tests that kill no mutant the others miss, and survived mutants (a missing test)
    timeout     UC7   waits whose timeout is far above what deliveries take
    gap         UC9   what no test covers

Each item has the reviews.csv columns, the decision left empty, so rows can be copied in once decided.
"""

import ast
import csv
import io
from datetime import date
from pathlib import Path

from ml import baselines, flaky, runtime

COLUMNS = ("date", "kind", "item", "partner", "decision", "reason")
TIMEOUT_SLACK = 2.0   # a timeout more than twice the proposal is worth a look
MIN_MUTANTS = 10      # tests that kill no mutant are named only after a run with at least this many


LIBRARIES = Path(__file__).resolve().parent.parent / "kafka-pipeline" / "libraries"


def current_timeouts(folder=LIBRARIES):
    """{Robot keyword: default timeout in seconds} for the wait keywords of the lab's Python libraries."""
    found = {}
    for path in sorted(Path(folder).glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.FunctionDef) and node.name.startswith("wait_for"):
                args = node.args.args[-len(node.args.defaults):] if node.args.defaults else []
                for arg, default in zip(args, node.args.defaults):
                    if arg.arg in ("timeout", "timeout_s") and isinstance(default, ast.Constant):
                        found[" ".join(w.capitalize() for w in node.name.split("_"))] = default.value
    return found


def _decided(reviews):
    return {(r["kind"], r["item"], r.get("partner", "")) for r in reviews if r.get("decision")}


def items(docs, text_pairs=None, mutation_result=None, current_timeouts=None, gap_result=None, reviews=None):
    reviews = baselines.reviews() if reviews is None else reviews
    decided = _decided(reviews)
    today = date.today().isoformat()
    out = []

    def add(kind, item, reason, partner=""):
        if (kind, item, partner) not in decided and (kind, partner, item) not in decided:
            out.append({"date": today, "kind": kind, "item": item, "partner": partner, "decision": "", "reason": reason})

    for t in flaky.assess(docs)["tests"] if docs else []:
        if t["verdict"] in ("flaky", "failing", "broken"):
            add("flaky", t["test"], t["text"])
    for p in (text_pairs or []):
        add("redundant", p["candidate"], f"{p['candidate_name']} says much the same as {p['partner_name']} "
            f"(similarity {p['similarity']:.2f}, contained {p['contained']:.2f})", p["partner"])
    if mutation_result:
        for p in mutation_result.get("same_behaviour", []):
            add("redundant", p["a"], f"kills the same mutants as {p['b']} (Jaccard {p['jaccard']:.2f})", p["b"])
        for v in mutation_result.get("value", []) if len(mutation_result["mutants"]) >= MIN_MUTANTS else []:
            if v["kills"] == 0:
                add("low-value", v["key"], f"{v['name']}: kills none of the {len(mutation_result['mutants'])} mutants")
        for s in mutation_result.get("survivors", []):
            add("low-value", s["id"], f"mutant survived every test: {s['description']} (a missing test?)")
    for t in runtime.timeouts(docs, current_timeouts or {}):
        if t["current_s"] and t["current_s"] > TIMEOUT_SLACK * t["proposed_s"]:
            add("timeout", t["keyword"], t["text"])
    if gap_result:
        for section in gap_result.values():
            if isinstance(section, dict):
                for line in section.get("text", []):
                    if line.startswith(("RPCs no test", "status codes no", "dead-letter reasons no", "principals with no")):
                        add("gap", line.split(":")[0], line)
    return out


def to_csv(rows):
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=COLUMNS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def lines(rows):
    if not rows:
        return ["review list: nothing to decide"]
    out = [f"review list: {len(rows)} item{'s' if len(rows) != 1 else ''} to decide (record decisions in ml/reviews.csv)"]
    for kind in ("flaky", "redundant", "low-value", "timeout", "gap"):
        mine = [r for r in rows if r["kind"] == kind]
        if mine:
            out.append(f"  {kind} ({len(mine)}):")
            out += [f"    {r['reason']}" if r["reason"].startswith(r["item"]) else
                    f"    {r['item']}" + (f" / {r['partner']}" if r["partner"] else "") + f": {r['reason']}"
                    for r in mine[:15]]
    return out
