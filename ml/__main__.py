"""
Stage 3, machine learning on the lab's own data (design: docs/design/stage-3-machine-learning.md). Advisory only.

    python -m ml status   --history H            what ML has: builds per comparison group, which use cases are on
    python -m ml insights [TARGET] --history H   ML's view of one build: TARGET is a suite (its last local
                                                 results), a build number in the history, or omitted (the latest)
    python -m ml gaps     --history H            coverage and traceability checks (UC9)
    python -m ml redundant [--at REV] [--score]  redundant tests by what they say (UC5): candidate pairs for review;
                                                 --at 3c6e83e^ --score: the tests before that review, scored
                                                 against the tests it removed (reviews.csv)
    python -m ml mutation --results DIR          the kill matrix of a mutation run (.\run.ps1 mutation): mutation
                                                 score, survivors, same-behaviour tests, set cover, test order (UC5,
                                                 UC6); --save (Jenkins) keeps it in S3 below ml/mutation/
    python -m ml headline FILE                   the one-line summary of insights written with --json
    python -m ml share FILE [--html OUT] [--push] an insights file as an HTML page (Jenkins archives it) and as
                                                 gauges for Grafana's ML Insights dashboard (Pushgateway)
    python -m ml review --history H              the review list: what ML asks a person to decide (UC4 to UC9);
                                                 --csv FILE writes it as reviews.csv rows, the decision left empty
    python -m ml evaluate --history H            every use case scored, with counts (lab-ml-train): --out FILE
                                                 writes the results document; --mutation FILE adds a kill matrix
                                                 (ml mutation --json); --baseline H2 adds lab-all's builds for
                                                 judging chaos builds; --save (Jenkins) keeps it in S3

H is a folder of downloaded evidence zips (or telemetry.json files), or "s3" (Jenkins: EVIDENCE_BUCKET and
EVIDENCE_REGION with the aws-evidence key; the history is updated with the builds added since, and kept below
ml/datasets/). Local runs never write to S3 or Xray.

    --xray            also compare the Robot tests with the project's Xray Tests (reads Xray, writes nothing)
    --json FILE       write the insights as JSON as well
    --save            Jenkins only: keep the insights in S3 (ml/insights/<job>/<build>.json) and the model cards
"""

import argparse
import copy
import json
import os
import sys
from pathlib import Path

from ml import dataset as ds
from ml import features, health, insights, registry, store
from ml import gaps as gaps_module
from telemetry.contract import TelemetryError, check

SUITES = ("grpc", "es", "kafka", "e2e", "all")


def _s3():
    bucket, region = os.environ.get("EVIDENCE_BUCKET", "").strip(), os.environ.get("EVIDENCE_REGION", "").strip()
    if not bucket or not region:
        raise TelemetryError("--history s3 needs EVIDENCE_BUCKET and EVIDENCE_REGION (set in Jenkins)")
    import boto3
    return boto3.client("s3", region_name=region), bucket


def load_history(history, job=None):
    """(dataset, notes, s3 and bucket or None)."""
    if history == "s3":
        s3, bucket = _s3()
        job = ds.safe_job(job or os.environ.get("JOB_NAME", ""))
        dataset, added, skipped = ds.update_from_s3(s3, bucket, job)
        notes = [f"history: {ds.describe(dataset)}; {added} new build{'s' if added != 1 else ''} read from the evidence"]
        notes += [f"  not read: {where}: {why}" for where, why in skipped]
        return dataset, notes, (s3, bucket)
    folder = Path(history)
    if not folder.is_dir():
        raise TelemetryError(f"{history}: not a folder of evidence zips (or 's3')")
    dataset, skipped = ds.from_folder(folder, job)
    return dataset, [f"history: {ds.describe(dataset)}"] + [f"  not read: {w}: {r}" for w, r in skipped], None


def _target(arg, dataset):
    if arg is None:
        return None
    if arg in SUITES:
        from evidence import bundle
        path = bundle.RESULTS / arg / "telemetry.json"
        if not path.exists():
            raise TelemetryError(f"{path} not found: run .\\run.ps1 telemetry {arg} first")
        doc = json.loads(path.read_text(encoding="utf-8"))
        check(doc)
        # the same build in the history (Jenkins: just uploaded) carries its evidence, for the lineage
        same = dataset.find(doc["build"]["build"])
        if (same is not None and same["build"]["job"] == doc["build"]["job"]
                and same["source"]["sha256"] == doc["source"]["sha256"]):
            return same
        if doc["build"]["job"] != dataset.job and dataset.job:
            # a local run, or a lab-chaos build (--baseline-job): judged as if it were the history job's next
            # build, so it is compared with that job's normal builds
            doc = copy.deepcopy(doc)
            doc["build"]["origin_job"], doc["build"]["origin_build"] = doc["build"]["job"], doc["build"]["build"]
            doc["build"].update(job=dataset.job, build=str(max(map(ds.build_number, dataset.docs), default=0) + 1))
        return doc
    found = dataset.find(arg)
    if found is None:
        raise TelemetryError(f"build {arg} is not in the history")
    return found


def _xray(enabled):
    if not enabled:
        return None
    from xray_publisher.xray_client import XrayClient, load_credentials
    client_id, secret, _ = load_credentials()
    return gaps_module.xray_tests(XrayClient(client_id, secret), os.environ.get("XRAY_PROJECT_KEY") or "SCRUM")


def cmd_status(args):
    dataset, notes, _ = load_history(args.history, args.job)
    for line in notes:
        print(line)
    groups = {}
    for doc in dataset.docs:
        groups.setdefault(features.group(doc), []).append(doc)
    for (job, parallel, segment), docs in sorted(groups.items(), key=lambda g: str(g[0])):
        normal = [d for d in docs if features.is_normal(d)]
        print(f"  {job}, Pabot {parallel}, {f'from build {segment}' if segment else 'from the first build'}: {len(docs)} builds, "
              f"{len(normal)} normal ({', '.join(d['build']['build'] for d in docs)})")
    if dataset.docs:
        latest = dataset.docs[-1]
        have = len(features.comparable(dataset.docs, latest)) + (1 if features.is_normal(latest) else 0)
        print(f"  UC1 statistics for the latest group: "
              f"{'on' if have > health.MIN_BUILDS else f'{have} of {health.MIN_BUILDS + 1} builds (5 to compare with, plus the new one)'}; "
              "UC4 flaky tests and UC9 gaps: on")
    return 0


def cmd_insights(args):
    dataset, notes, remote = load_history(args.history, args.baseline_job or args.job)
    if args.baseline_job and remote:
        # this job's own history grows too (lab-chaos: the benchmark's builds, for the evaluation)
        own = ds.safe_job(args.job or os.environ.get("JOB_NAME", ""))
        mine, added, _ = ds.update_from_s3(*remote, own)
        notes.append(f"{own}: {ds.describe(mine)}; {added} new")
    for line in notes:
        print(line)
    target = _target(args.target, dataset)
    insight = insights.for_build(dataset, target, _xray(args.xray))
    for line in insights.lines(insight):
        print(line)
    print(insights.headline(insight))
    if args.json:
        Path(args.json).write_text(json.dumps(insight, indent=1), encoding="utf-8")
        print(f"written to {args.json}")
    if args.save:
        if not remote:
            raise TelemetryError("--save keeps the insights in S3: only with --history s3 (Jenkins)")
        origin = insight.get("judged_as") or {"job": insight["job"], "build": insight["build"]}
        if origin["job"] == "local" or not str(origin["build"]).isdigit():
            raise TelemetryError("--save keeps a Jenkins build's insights: this is a local run")
        s3, bucket = remote
        key = f"ml/insights/{ds.safe_job(origin['job'])}/{origin['build']}.json"
        store.put_json(s3, bucket, key, insight)
        for model, purpose in ((health.MODEL, "UC1 build health: is this build normal, and why not"),):
            registry.save_card(s3, bucket, registry.card(model, purpose, dataset, len(dataset.records),
                                                         sorted(features.build_features(dataset.docs[-1]))))
        print(f"kept in S3: {key}")
    return 0


def cmd_gaps(args):
    dataset, notes, _ = load_history(args.history, args.job)
    for line in notes:
        print(line)
    for line in gaps_module.lines(gaps_module.assess(dataset.docs, _xray(args.xray))):
        print(f"  {line}")
    return 0


def cmd_redundant(args):
    from ml import redundancy
    tests = redundancy.tests_at(args.at) if args.at else redundancy.robot_tests()
    result = redundancy.score_review(tests) if args.score else redundancy.candidates(tests)
    for line in (redundancy.lines_score(result) if args.score else redundancy.lines_candidates(result)):
        print(line)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(f"written to {args.json}")
    return 0


def cmd_mutation(args):
    from ml import mutation, redundancy
    runs = mutation.read_runs(args.results)
    if not runs:
        raise TelemetryError(f"no */output.xml in {args.results}: run .\\run.ps1 mutation first")
    result = mutation.analyse(runs, redundancy.candidates(redundancy.robot_tests())["pairs"])
    for line in mutation.lines(result):
        print(line)
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(f"written to {args.json}")
    if args.save:
        s3, bucket = _s3()
        job = ds.safe_job(os.environ.get("JOB_NAME", "") or "lab-mutation")
        number = os.environ.get("BUILD_NUMBER", "").strip()
        if not number.isdigit():
            raise TelemetryError("--save needs Jenkins' BUILD_NUMBER")
        key = f"ml/mutation/{job}/{number}.json"
        store.put_json(s3, bucket, key, {**result, "build": number, "code_commit": registry.code_commit()})
        store.put_json(s3, bucket, f"ml/mutation/{job}/latest.json", {"key": key, "build": number})
        print(f"kept in S3: {key}")
    return 0


def cmd_share(args):
    from ml import share
    insight = json.loads(Path(args.file).read_text(encoding="utf-8"))
    if args.html:
        Path(args.html).write_text(share.html(insight), encoding="utf-8")
        print(f"written to {args.html}")
    if args.push:
        try:
            gateway, job = share.push(insight)
            print(f"ML gauges pushed to {gateway} (job {job}, source ml)")
        except OSError as error:
            print(f"WARNING: ML gauges not pushed ({error}): is the observability stack running?")
    return 0


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


def _mutation(arg):
    """A kill matrix from a file (ml mutation --json), or "s3": the latest one lab-mutation kept (or None)."""
    if arg != "s3":
        return _read_json(arg)
    s3, bucket = _s3()
    job = os.environ.get("ML_MUTATION_JOB", "lab-mutation")
    try:
        latest = store.get_json(s3, bucket, f"ml/mutation/{ds.safe_job(job)}/latest.json")
        matrix = store.get_json(s3, bucket, latest["key"]) if latest else None
    except store.StoreError as error:
        print(f"  the kill matrix could not be read ({error}): UC6 left out")
        return None
    if matrix is None:
        print(f"  no kill matrix from {job} in S3 yet: UC6 left out")
    return matrix


def cmd_review(args):
    from ml import redundancy, review
    dataset, notes, _ = load_history(args.history, args.job)
    for line in notes:
        print(line)
    docs = dataset.docs
    rows = review.items(docs, redundancy.candidates(redundancy.robot_tests())["pairs"], _mutation(args.mutation),
                        review.current_timeouts(), gaps_module.assess(docs))
    for line in review.lines(rows):
        print(line)
    if args.csv:
        Path(args.csv).write_text(review.to_csv(rows), encoding="utf-8")
        print(f"written to {args.csv}")
    return 0


def cmd_evaluate(args):
    from datetime import datetime, timezone
    from ml import evaluate, redundancy
    dataset, notes, s3 = load_history(args.history, args.job)
    baseline = []
    if args.baseline:
        base, more, _ = load_history(args.baseline, "lab-all" if args.baseline == "s3" else None)
        notes += more
        baseline = base.docs
    for line in notes:
        print(line)
    try:
        review_scores = redundancy.score_review(redundancy.tests_at("3c6e83e^"))
    except (OSError, ValueError, RuntimeError) as error:  # no git history (e.g. a source zip)
        print(f"  UC5 not scored: {error}")
        review_scores = None
    result = evaluate.run(dataset.docs, baseline, _mutation(args.mutation), review_scores)
    generated = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    document = evaluate.markdown(result, generated, registry.code_commit())
    print(document)
    if args.out:
        Path(args.out).write_text(document, encoding="utf-8")
        print(f"written to {args.out}")
    if args.json:
        Path(args.json).write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(f"written to {args.json}")
    if args.save:
        if s3 is None:
            raise TelemetryError("--save is for Jenkins, with --history s3: local runs never write to S3")
        number = os.environ.get("BUILD_NUMBER", "").strip()
        if not number.isdigit():
            raise TelemetryError("--save needs Jenkins' BUILD_NUMBER")
        client, bucket = s3
        key = f"ml/evaluations/{number}.json"
        store.put_json(client, bucket, key, {**result, "generated": generated, "code_commit": registry.code_commit()})
        store.put_json(client, bucket, "ml/evaluations/latest.json", {"key": key, "build": number})
        builds = result["data"]["builds"]
        for model, purpose, scores in evaluate.model_cards(result):
            registry.save_card(client, bucket, registry.card(
                model, purpose, dataset, builds, [], scores,
                [f"scored on {builds} builds; advisory only", f"no claim from fewer than {evaluate.MIN_CASES} cases"]))
        print(f"kept in S3: {key} and {len(evaluate.model_cards(result))} model cards")
    return 0


def cmd_headline(args):
    print(insights.headline(json.loads(Path(args.file).read_text(encoding="utf-8"))))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m ml", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, helptext in (("status", "what ML has"), ("insights", "ML's view of one build"),
                           ("gaps", "coverage and traceability")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("--history", required=True, help="a folder of evidence zips, or s3 (Jenkins)")
        p.add_argument("--job", help="the job, when the history holds several")
        if name != "status":
            p.add_argument("--xray", action="store_true", help="compare with the project's Xray Tests")
        if name == "insights":
            p.add_argument("target", nargs="?", help="a suite, a build number, or nothing for the latest")
            p.add_argument("--json", help="also write the insights to this file")
            p.add_argument("--save", action="store_true", help="Jenkins: keep the insights in S3")
            p.add_argument("--baseline-job", help="judge the build against this job's builds (lab-chaos: lab-all)")
    sub.add_parser("headline", help="the one-line summary of an insights file").add_argument("file")
    p = sub.add_parser("mutation", help="the kill matrix of a mutation run (UC5, UC6)")
    p.add_argument("--results", required=True, help="results\\mutation, with <mutant>\\output.xml folders")
    p.add_argument("--json", help="also write the result to this file")
    p.add_argument("--save", action="store_true", help="Jenkins: keep the kill matrix in S3")
    p = sub.add_parser("redundant", help="redundant tests by what they say (UC5)")
    p.add_argument("--at", help="the tests as they were at this git revision, e.g. 3c6e83e^")
    p.add_argument("--score", action="store_true", help="score against the tests review removed (reviews.csv)")
    p.add_argument("--json", help="also write the result to this file")
    p = sub.add_parser("share", help="an insights file as HTML and as Grafana gauges")
    p.add_argument("file", help="an insights file (ml insights --json)")
    p.add_argument("--html", help="write the HTML page here")
    p.add_argument("--push", action="store_true", help="push the gauges to Pushgateway (a warning if it is down)")
    p = sub.add_parser("review", help="the review list: what ML asks a person to decide")
    p.add_argument("--history", required=True, help="a folder of evidence zips, or s3 (Jenkins)")
    p.add_argument("--job", help="the job, when the history holds several")
    p.add_argument("--mutation", help="a kill matrix (ml mutation --json), or s3, for UC6 items")
    p.add_argument("--csv", help="write the items as reviews.csv rows here")
    p = sub.add_parser("evaluate", help="every use case scored, with counts")
    p.add_argument("--history", required=True, help="a folder of evidence zips, or s3 (Jenkins)")
    p.add_argument("--job", help="the job, when the history holds several")
    p.add_argument("--baseline", help="lab-all's history too (a folder, or s3), for judging chaos builds")
    p.add_argument("--mutation", help="a kill matrix (ml mutation --json), or s3: lab-mutation's latest")
    p.add_argument("--out", help="write the results document (Markdown) here")
    p.add_argument("--json", help="also write the scores as JSON")
    p.add_argument("--save", action="store_true", help="Jenkins: keep the scores in S3 below ml/evaluations/")
    args = parser.parse_args(argv)
    try:
        return {"status": cmd_status, "insights": cmd_insights, "gaps": cmd_gaps,
                "headline": cmd_headline, "redundant": cmd_redundant, "mutation": cmd_mutation,
                "share": cmd_share, "review": cmd_review, "evaluate": cmd_evaluate}[args.command](args)
    except (TelemetryError, store.StoreError, OSError, ValueError) as error:
        print(f"ML: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
