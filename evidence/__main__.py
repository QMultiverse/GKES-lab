"""
Build evidence in AWS S3.

    python -m evidence prefix                       the build's S3 folder (Jenkins passes it to the Xray upload)
    python -m evidence preview --suite all          what would be uploaded: the zip and its manifest, written to
                                                    results/<suite>/evidence-preview.zip and evidence-preview.json
    python -m evidence upload --suite all           upload the zip (Jenkins only: refuses when BUILD_URL is not set)
    python -m evidence verify ZIP_OR_FOLDER         check a downloaded evidence zip (or folder) against its manifest

Each build's evidence is one zip in S3, so it is one download.

upload needs EVIDENCE_BUCKET and EVIDENCE_REGION (Jenkins global properties) and the aws-evidence key as
AWS_ACCESS_KEY_ID / AWS_SECRET_ACCESS_KEY (the Jenkins credential). See infra/README.md.
"""

import argparse
import json
import os
import sys
from pathlib import Path

from evidence import bundle
from evidence.bundle import EvidenceError

SUITES = ["grpc", "es", "kafka", "e2e", "all"]


def _bundle(suite, folder=None):
    """(files, manifest) for a suite; stops if a file holds a secret."""
    files = bundle.collect(suite)
    info = bundle.build_info()
    folder = folder or bundle.prefix(info)
    hits = bundle.find_secrets(files, bundle.secret_values())
    if hits:
        found = "; ".join(f"{path.relative_to(bundle.RESULTS).as_posix()}: {name}" for path, name in hits)
        raise EvidenceError(f"Secret found, nothing uploaded ({found}). Remove it from the results first.")
    return files, bundle.manifest(suite, files, info, folder, bundle.RESULTS)


def _size(n):
    return f"{n / 1_000_000:.1f} MB" if n >= 100_000 else f"{n / 1000:.0f} kB"


def cmd_prefix(args):
    print(bundle.prefix(bundle.build_info()))
    return 0


def cmd_preview(args):
    files, manifest = _bundle(args.suite)
    folder = bundle.RESULTS / args.suite
    out = folder / "evidence-preview.json"
    out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    data = bundle.make_archive(files, bundle.RESULTS, manifest)
    archive = folder / "evidence-preview.zip"
    archive.write_bytes(data)
    size = sum(f["bytes"] for f in manifest["files"])
    print(f"Would upload {manifest['archive']} to {manifest['s3_prefix']}: {len(files)} files + manifest.json, "
          f"{_size(size)}, {_size(len(data))} zipped")
    for f in manifest["files"]:
        print(f"  {f['path']:<40} {_size(f['bytes']):>9}  sha256 {f['sha256'][:16]}...")
    print(f"No secrets found. Nothing uploaded. The zip as it would be uploaded: {archive}")
    return 0


def cmd_upload(args):
    if not os.environ.get("BUILD_URL"):
        raise EvidenceError("Refusing to upload: evidence is uploaded only by Jenkins (BUILD_URL is not set). "
                            "Use preview to see what would be uploaded.")
    bucket, region = os.environ.get("EVIDENCE_BUCKET", "").strip(), os.environ.get("EVIDENCE_REGION", "").strip()
    if not bucket or not region:
        raise EvidenceError("EVIDENCE_BUCKET and EVIDENCE_REGION must be set (Jenkins: Manage Jenkins -> System "
                            "-> Global properties; see infra/README.md)")
    import boto3  # here, so the other commands work without AWS libraries configured
    from evidence import store

    files, manifest = _bundle(args.suite, args.prefix or None)
    data = bundle.make_archive(files, bundle.RESULTS, manifest)
    s3 = boto3.client("s3", region_name=region)
    summary = store.upload(s3, bucket, manifest["s3_prefix"], manifest["archive"], data, len(files) + 1)
    store.check_delete_refused(s3, bucket, manifest["s3_prefix"])
    summary.update(results=manifest["results"], xray_test_execution=manifest["xray_test_execution"],
                   delete_refused=True)
    if args.result_file:
        args.result_file.parent.mkdir(parents=True, exist_ok=True)
        args.result_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"Evidence uploaded: {summary['archive']} ({summary['files']} files, {_size(summary['bytes'])} zipped), "
          f"checksum confirmed by S3, to {summary['prefix']} in the evidence bucket. Delete check: refused, as it "
          f"must be.")
    print(f"Evidence zip SHA-256: {summary['sha256']} (compare with evidence-verify on a download)")
    return 0


def cmd_verify(args):
    ok, missing, wrong, extra = bundle.verify(args.path)
    where = "zip" if args.path.is_file() else "folder"
    if args.path.is_file():
        print(f"Zip SHA-256: {bundle.sha256(args.path)} (the build log shows the SHA-256 it uploaded)")
    for path in ok:
        print(f"  OK       {path}")
    for path in wrong:
        print(f"  CHANGED  {path}  (its SHA-256 does not match the manifest)")
    for path in extra:
        print(f"  EXTRA    {path}  (in the zip, but not in the manifest)")
    for path in missing:
        print(f"  -        {path}  (not in the {where})")
    print(f"{len(ok)} match, {len(wrong)} changed, {len(extra)} extra, {len(missing)} missing")
    return 1 if wrong or extra or (missing and where == "zip") else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m evidence", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("prefix", help="print the build's S3 folder")
    pre = sub.add_parser("preview", help="show what would be uploaded; upload nothing")
    pre.add_argument("--suite", required=True, choices=SUITES)
    up = sub.add_parser("upload", help="upload the evidence (Jenkins only)")
    up.add_argument("--suite", required=True, choices=SUITES)
    up.add_argument("--prefix", help="the S3 folder (default: from the build)")
    up.add_argument("--result-file", type=Path, help="write a summary here as JSON")
    ver = sub.add_parser("verify", help="check downloaded evidence against its manifest.json")
    ver.add_argument("path", type=Path, help="the downloaded evidence zip, or a folder holding manifest.json")
    args = parser.parse_args(argv)
    try:
        return {"prefix": cmd_prefix, "preview": cmd_preview, "upload": cmd_upload, "verify": cmd_verify}[
            args.command](args)
    except (EvidenceError, FileNotFoundError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
