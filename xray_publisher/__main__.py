"""
Command line for the Robot Framework -> Xray publisher.

  python -m xray_publisher publish --suite grpc --plan "Regression"
  python -m xray_publisher publish --suite all --plan "Regression"    (results\all: one Test Execution, each
                                                                      test in its own suite's Test Set)
  python -m xray_publisher publish --suite grpc --plan "Regression" --dry-run results/grpc/xray-preview.json
  python -m xray_publisher publish --output path/to/output.xml --test-set "My set" --plan "Regression"
  python -m xray_publisher check
  python -m xray_publisher tags --suite grpc
  python -m xray_publisher create --suite kafka --output results/xray-create/kafka/output.xml
  python -m xray_publisher ml-insights --insights results/all/ml-insights.json --result-file results/all/xray-result.json

publish uploads only from a Jenkins build (BUILD_URL is set): runs on developer machines never upload.
Use --dry-run locally to see what would be sent. check only reads from Xray (credentials and project).
tags reads the tests' keys from Xray and adds them as tags in the suite's .robot file (review, then commit).
create is the one local command that writes to Xray: it creates a suite's missing tests (definitions only,
never results) from a Robot dry run, adds them to the suite's Test Set and tags them; it asks first.
ml-insights (stage 3) adds the build's "ML insights" section to its Test Execution as a comment, from Jenkins
only (--dry-run FILE locally): the verdict, likely cause, flagged tests and model versions; advisory only.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from .jira_client import JiraError, jira_from_environment
from .publisher import Publisher, dry_run
from .robot_results import read_output
from .robot_tags import add_key_tags, keys_by_label, robot_tests
from .xray_client import XrayClient, XrayError, load_credentials

# The lab's suites: where run.ps1 writes their results, the Xray Test Set each one belongs to, and its tests
SUITES = {
    "grpc": ("results/grpc/output.xml", "gRPC service", "grpc-service/tests/grpc_employee_tests.robot"),
    "kafka": ("results/kafka/output.xml", "Kafka pipeline", "kafka-pipeline/tests/kafka_es_pipeline_tests.robot"),
    "es": ("results/es/output.xml", "Elasticsearch", "elasticsearch-tests/tests/elasticsearch_tests.robot"),
    "e2e": ("results/e2e/output.xml", "End to end", "end-to-end/tests/employee_flow_tests.robot"),
}
ALL_OUTPUT = "results/all/output.xml"  # the suites' results merged by run.ps1 combine


def suite_test_set(test):
    """The Test Set of a test in the merged results: that of the suite whose .robot file it comes from."""
    name = Path(test.source).name if test.source else ""
    for _, test_set, robot_file in SUITES.values():
        if Path(robot_file).name == name:
            return test_set
    raise ValueError(f"Test '{test.name}' comes from {test.source or 'an unknown file'}, which is not one of the "
                     f"lab's suites: no Test Set for it")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m xray_publisher", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    pub = sub.add_parser("publish", help="publish a Robot output.xml to Xray (Jenkins only, or --dry-run)")
    pub.add_argument("--suite", choices=sorted(SUITES) + ["all"],
                     help="lab suite (sets --output and --test-set), or all: the merged results, as one Test Execution")
    pub.add_argument("--output", type=Path, help="Robot Framework output.xml")
    pub.add_argument("--project", default=os.environ.get("XRAY_PROJECT_KEY"), help="Jira project key (XRAY_PROJECT_KEY)")
    pub.add_argument("--test-set", help="Test Set name: found by exact name, created if missing")
    pub.add_argument("--plan", required=True, help="Test Plan name: found by exact name, created if missing")
    pub.add_argument("--environment", default="", help="Xray test environment, e.g. jenkins")
    pub.add_argument("--summary", default="", help="Test Execution summary (default: test set and build)")
    pub.add_argument("--result-file", type=Path, help="write the created issue keys here as JSON")
    pub.add_argument("--dry-run", type=Path, metavar="FILE", help="write what would be sent to FILE; send nothing")

    chk = sub.add_parser("check", help="read-only: check the credentials and list the project's Xray issues")
    chk.add_argument("--project", default=os.environ.get("XRAY_PROJECT_KEY"), help="Jira project key")

    tag = sub.add_parser("tags", help="add the tests' Xray keys as tags in a suite's .robot file")
    tag.add_argument("--suite", required=True, choices=sorted(SUITES), help="lab suite")
    tag.add_argument("--project", default=os.environ.get("XRAY_PROJECT_KEY"), help="Jira project key")

    new = sub.add_parser("create", help="create a suite's missing Xray tests from a Robot dry run, and tag them")
    new.add_argument("--suite", required=True, choices=sorted(SUITES), help="lab suite")
    new.add_argument("--output", required=True, type=Path, help="output.xml of a Robot --dryrun of the suite")
    new.add_argument("--project", default=os.environ.get("XRAY_PROJECT_KEY"), help="Jira project key")
    new.add_argument("--yes", action="store_true", help="do not ask before creating")

    ml = sub.add_parser("ml-insights", help="add the build's ML insights to its Test Execution (Jenkins only, "
                                            "or --dry-run)")
    ml.add_argument("--insights", required=True, type=Path, help="the insights file (python -m ml insights --json)")
    ml.add_argument("--result-file", required=True, type=Path, help="the publish step's result file (its Test "
                                                                       "Execution key)")
    ml.add_argument("--project", default=os.environ.get("XRAY_PROJECT_KEY"), help="Jira project key")
    ml.add_argument("--dry-run", type=Path, metavar="FILE", help="write the comment to FILE; send nothing")

    args = parser.parse_args(argv)
    if args.command == "publish":
        if args.suite == "all":
            args.output = args.output or Path(ALL_OUTPUT)
            args.test_set = args.test_set or suite_test_set
        elif args.suite:
            default_output, default_set, _ = SUITES[args.suite]
            args.output = args.output or Path(default_output)
            args.test_set = args.test_set or default_set
        if not args.output or not args.test_set:
            parser.error("give --suite, or both --output and --test-set")
    if not args.project and args.command != "ml-insights":
        parser.error("--project (or XRAY_PROJECT_KEY) is required")
    try:
        return {"publish": publish, "check": check, "tags": tags, "create": create,
                "ml-insights": ml_insights}[args.command](args)
    except (XrayError, JiraError, ValueError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


def publish(args):
    if not args.output.exists():
        raise FileNotFoundError(f"{args.output} not found: did the tests run?")
    build = os.environ.get("BUILD_URL")
    title = "All suites" if callable(args.test_set) else args.test_set
    summary = args.summary or f"{title} - {os.environ.get('JOB_NAME', 'local')} #{os.environ.get('BUILD_NUMBER', '-')}"
    description = "\n".join(line for line in [
        "Robot Framework results published by xray_publisher.",
        f"Jenkins build: {build}" if build else "",
        f"Git commit: {os.environ['GIT_COMMIT']}" if os.environ.get("GIT_COMMIT") else "",
        f"Agent: {os.environ['NODE_NAME']}" if os.environ.get("NODE_NAME") else "",
        # The build's folder in the S3 evidence bucket (python -m evidence prefix; the bucket name is left out)
        f"Evidence in S3 (kept 180 days): {os.environ['EVIDENCE_PREFIX']}" if os.environ.get("EVIDENCE_PREFIX") else "",
    ] if line)

    if args.dry_run:
        preview = dry_run(args.output, args.project, args.test_set, args.plan, summary, description, args.environment)
        args.dry_run.parent.mkdir(parents=True, exist_ok=True)
        args.dry_run.write_text(json.dumps(preview, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Dry run: {len(preview['tests'])} tests ({len(preview['untagged'])} without a key tag) -> "
              f"Test Set '{preview['testSet']}', Test Plan '{args.plan}'. Nothing sent. Preview: {args.dry_run}")
        return 0

    if not build:
        raise ValueError("Refusing to upload: publishing to Xray only runs in Jenkins (BUILD_URL is not set). "
                         "Use --dry-run FILE to preview locally.")

    jira = jira_from_environment()  # checked first, so a run is never published without its reports
    cid, secret, _ = load_credentials()
    client = XrayClient(cid, secret)
    result = Publisher(client, args.project, jira=jira).publish(args.output, args.test_set, args.plan, summary,
                                                                description, args.environment or None)
    if args.result_file:
        args.result_file.parent.mkdir(parents=True, exist_ok=True)
        args.result_file.write_text(json.dumps(result, indent=2), encoding="utf-8")
    if result["testExecution"]:
        link = f" {jira.base_url}/browse/{result['testExecution']}"
        print(f"Published: Test Execution {result['testExecution']}{link} (Test Plan {result['testPlan']}, "
              f"Test Set{'s' if ',' in result['testSet'] else ''} {result['testSet']})")
    return 0


def check(args):
    cid, secret, source = load_credentials()
    client = XrayClient(cid, secret)
    print(f"Authenticated with Xray using {source}")
    jql = f'project = "{args.project}"'
    tests = client.find_tests(jql)
    sets = client.find_test_sets(jql)
    plans = client.find_test_plans(jql)
    print(f"Project {args.project}: {len(tests)} tests, {len(sets)} test sets, {len(plans)} test plans")
    for kind, items in (("Test Set", sets), ("Test Plan", plans)):
        for item in items:
            print(f"  {kind} {item['jira']['key']}: {item['jira'].get('summary')}")
    return 0


def tags(args):
    robot_file = Path(SUITES[args.suite][2])
    tests = robot_tests(robot_file, args.project)
    untagged = [(name, label) for name, label, key in tests if not key]
    print(f"{robot_file}: {len(tests)} tests, {len(tests) - len(untagged)} already have a key tag")
    if not untagged:
        return 0
    cid, secret, _ = load_credentials()
    found = keys_by_label(XrayClient(cid, secret), args.project, [label for _, label in untagged])
    keys = {name: found[label] for name, label in untagged if label in found}
    for change in add_key_tags(robot_file, keys):
        print(f"  {change.key:<12} {change.test}")
    missing = [name for name, label in untagged if label not in found]
    if missing:
        print(f"{len(missing)} tests are not in Xray yet (the next Jenkins build creates them):")
        for name in missing:
            print(f"  {name}")
    if keys:
        print(f"Added {len(keys)} key tags to {robot_file}: review with git diff, then commit.")
    return 0


def ml_insights(args):
    """The "ML insights" section of the build's Test Execution, as a Jira comment (stage 3, advisory)."""
    from ml import share
    insight = json.loads(args.insights.read_text(encoding="utf-8"))
    insight.setdefault("suite", args.insights.parent.name)
    result = json.loads(args.result_file.read_text(encoding="utf-8"))
    key = result.get("testExecution")
    if not key:
        print("No Test Execution for this build: no ML insights added to Xray")
        return 0
    body = share.xray(insight, os.environ.get("BUILD_URL"))
    if args.dry_run:
        args.dry_run.parent.mkdir(parents=True, exist_ok=True)
        args.dry_run.write_text(json.dumps({"issue": key, "body": body}, indent=2), encoding="utf-8")
        print(f"Dry run: the ML insights comment for {key} -> {args.dry_run}. Nothing sent.")
        return 0
    if not os.environ.get("BUILD_URL"):
        raise ValueError("Refusing to comment: only Jenkins writes to Xray (BUILD_URL is not set). Use --dry-run FILE.")
    jira = jira_from_environment()
    jira.comment(key, body)
    print(f"ML insights added to {key}: {jira.base_url}/browse/{key}")
    return 0


def create(args):
    _, test_set, robot_file = SUITES[args.suite]
    tests = read_output(args.output)
    if not tests:
        raise ValueError(f"No tests in {args.output}")
    client = XrayClient(*load_credentials()[:2])
    publisher = Publisher(client, args.project)
    plan = publisher.plan_creation(tests)
    to_create = [t for t, existing in plan if existing is None]
    to_tag = [(t, e) for t, e in plan if e is not None]
    print(f"{robot_file}: {len(tests)} tests, {len(tests) - len(plan)} already have a key tag")
    if not plan:
        return 0
    if to_create:
        print(f"Create {len(to_create)} Robot tests in {args.project} (definitions only, no results):")
        for t in to_create:
            print(f"  {t.name}")
    if to_tag:
        print(f"Already in Xray, only to be tagged: {len(to_tag)}")
        for t, e in to_tag:
            print(f"  {e['jira']['key']:<12} {t.name}")
    print(f"Then add them to the Test Set '{test_set}' and write their key tags into {robot_file}.")
    if not args.yes:
        try:
            answer = input("Type yes to go ahead: ")
        except EOFError:
            answer = ""
        if answer.strip().lower() != "yes":
            print("Cancelled: nothing changed.")
            return 0
    keys = publisher.create_tests(plan, test_set)
    for change in add_key_tags(robot_file, keys):
        print(f"  {change.key:<12} {change.test}")
    print(f"Tagged {len(keys)} tests in {robot_file}: review with git diff, then commit.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
