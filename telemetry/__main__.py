"""
Build telemetry (design: docs/design/stage-1-build-telemetry.md).

    python -m telemetry build --suite all     write results/<suite>/telemetry.json from results/<suite>/output.xml
                                              (Jenkins runs it before the evidence upload, which zips it)
    python -m telemetry push --suite all      send results/<suite>/telemetry.json to Pushgateway (observability:
                                              Grafana's Test trends dashboard)
    python -m telemetry summary TARGET        summarise telemetry: TARGET is a suite (its last results), an
                                              evidence zip, a telemetry.json, or a folder of zips
    python -m telemetry host --suite kafka    write results/<suite>/host.json: the PC's free memory now
                                              (run.ps1 does it as each suite starts)

build exits 1, writing nothing, when the results cannot be read or the telemetry breaks its contract: Jenkins
then warns and uploads the evidence without it. It asks Prometheus (PROMETHEUS_URL, default 127.0.0.1:9090)
what the services did during the run; if it is not running, service_metrics is null. push exits 1 when
Pushgateway (PUSHGATEWAY_URL, default 127.0.0.1:9091) does not answer: Jenkins warns and carries on.
"""

import argparse
import json
import statistics
import sys
from pathlib import Path

from telemetry import build, host, push, read, snapshot
from telemetry.contract import TelemetryError, check

SUITES = ["grpc", "es", "kafka", "e2e", "all"]


def _documents(target):
    """(documents, skipped) for a summary target."""
    from evidence import bundle

    path = Path(target)
    if target in SUITES and not path.exists():
        results = bundle.RESULTS / target
        written = results / build.FILE_NAME
        if written.exists():
            return [json.loads(written.read_text(encoding="utf-8"))], []
        output = results / "output.xml"
        if not output.exists():
            raise TelemetryError(f"{output} not found: run the {target} suite first")
        doc = build.from_output_xml(output.read_bytes(), f"{target}/output.xml", bundle.build_info(),
                                    bundle.xray_execution(target), build.parallel_tests())
        check(doc)
        return [doc], []
    if path.is_dir():
        return read.documents_from_folder(path)
    if path.suffix.lower() == ".zip":
        return [read.from_zip(path, str(path))], []
    if path.is_file():
        doc = json.loads(path.read_text(encoding="utf-8"))
        check(doc)
        return [doc], []
    raise TelemetryError(f"{target}: not a suite ({', '.join(SUITES)}), a zip, a telemetry.json or a folder")


def summary_lines(docs):
    lines = []
    for doc in docs:
        b = doc["build"]
        origin = f"  ({doc['origin']})" if doc.get("origin") == read.REBUILT else ""
        lines.append(f"{b['job']} #{b['build']} {b['commit'][:7]}: {b['passed']} passed, {b['failed']} failed, "
                     f"{b['skipped']} skipped in {b['elapsed_s']:.0f} s{origin}")
    if len(docs) == 1:
        doc = docs[0]
        lines.append("  per suite: " + ", ".join(f"{name} {sec:.0f} s" for name, sec in
                                                 doc["build"]["suite_elapsed"].items()))
        lines.append("  slowest tests:")
        for t in sorted(doc["tests"], key=lambda t: -t["elapsed_s"])[:5]:
            lines.append(f"    {t['elapsed_s']:7.2f} s  {t['test_name']}  ({t['xray_key'] or 'no Xray key'})")
    waits = {}
    for doc in docs:
        for w in doc["waits"]:
            waits.setdefault(w["keyword"], []).append(w)
    if waits:
        lines.append(f"  waits (the pipeline's delivery times{', all builds' if len(docs) > 1 else ''}):")
        for keyword, found in sorted(waits.items()):
            secs = [w["elapsed_s"] for w in found]
            failed = sum(1 for w in found if w["status"] == "FAIL")
            lines.append(f"    {keyword:<42} {len(secs):>3} calls  min {min(secs):.2f} s  "
                         f"median {statistics.median(secs):.2f} s  max {max(secs):.2f} s"
                         + (f"  {failed} timed out" if failed else ""))
    return lines


def cmd_build(args):
    target, doc, note = build.write(args.suite)
    print(f"Telemetry: {len(doc['tests'])} tests, {len(doc['waits'])} waits, contract checked; written to "
          f"{target.relative_to(target.parents[2]).as_posix()} (zipped with the evidence)")
    for line in summary_lines([doc])[1:]:
        print(line)
    metrics = doc["build"]["service_metrics"]
    if metrics:
        print(f"  services over the last {metrics['window_s']} s: {snapshot.describe(metrics)}")
    else:
        print(f"  services: no figures, so service_metrics is null ({note}); start the observability stack "
              "to have them")
    return 0


def cmd_push(args):
    from evidence import bundle

    source = bundle.RESULTS / args.suite / build.FILE_NAME
    if not source.exists():
        raise TelemetryError(f"{source} not found: run python -m telemetry build --suite {args.suite} first")
    doc = json.loads(source.read_text(encoding="utf-8"))
    check(doc)
    gateway, job = push.push(doc)
    print(f"Pushed {doc['build']['job']} #{doc['build']['build']} to {gateway} (job {job}): "
          f"{len(doc['tests'])} test times, {len({w['keyword'] for w in doc['waits']})} wait keywords")
    return 0


def cmd_host(args):
    from evidence import bundle

    target = host.write(bundle.RESULTS / args.suite)
    sample = json.loads(target.read_text(encoding="utf-8"))
    print(f"Host: {sample['free_memory_mb']} MB of {sample['total_memory_mb']} MB free "
          f"({sample['memory_load_pct']}% in use), written to {target}")
    return 0


def cmd_summary(args):
    docs, skipped = _documents(args.target)
    for line in summary_lines(docs):
        print(line)
    for where, reason in skipped:
        print(f"  not read: {where}: {reason}")
    if not docs:
        print("No telemetry found.")
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m telemetry", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="write results/<suite>/telemetry.json")
    b.add_argument("--suite", required=True, choices=SUITES)
    p = sub.add_parser("push", help="send results/<suite>/telemetry.json to Pushgateway")
    p.add_argument("--suite", required=True, choices=SUITES)
    s = sub.add_parser("summary", help="summarise telemetry")
    s.add_argument("target", help="a suite, an evidence zip, a telemetry.json, or a folder of zips")
    h = sub.add_parser("host", help="write results/<suite>/host.json")
    h.add_argument("--suite", required=True, choices=SUITES)
    args = parser.parse_args(argv)
    try:
        return {"build": cmd_build, "push": cmd_push, "summary": cmd_summary,
                "host": cmd_host}[args.command](args)
    except (TelemetryError, OSError, ValueError) as error:
        label = {"build": "Telemetry not written", "push": "Telemetry not pushed"}.get(args.command, "ERROR")
        print(f"{label}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
