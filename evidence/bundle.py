"""
What one build's evidence is: the files, their SHA-256 hashes, and the manifest that lists them.

Files: everything in results/<suite>/ (for "all", the merged results of every suite), and results/healthcheck.json
when there is one. Before anything leaves the machine, every file is searched for the lab's secrets (the lab
secrets file's values, and the Xray, Jira and AWS secrets Jenkins hands to its steps): one found, nothing is
uploaded.

S3: one zip per build, so the evidence is one download: evidence/<job>/<yyyy>/<mm>/<dd>/<build>-<commit>/
evidence-<job>-<build>-<commit>.zip, e.g. evidence/lab-all/2026/12/25/15-11ce2fe/evidence-lab-all-15-11ce2fe.zip.
Inside, the files keep their path below results/ (all/log.html, healthcheck.json), with manifest.json at the top.
"""

import hashlib
import io
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from security import lab_secrets

REPO = Path(__file__).resolve().parent.parent
RESULTS = REPO / "results"
MANIFEST = "manifest.json"
# Written by this package into results/<suite>/: not evidence themselves
OWN_FILES = {"evidence-preview.json", "evidence-preview.zip", "evidence-result.json"}
# Secrets Jenkins may hand to a step as environment variables
SECRET_ENV = ("AWS_SECRET_ACCESS_KEY", "XRAY_CLIENT_SECRET", "JIRA_API_TOKEN")
MIN_SECRET_LENGTH = 8  # shorter values would match by chance


class EvidenceError(Exception):
    pass


def collect(suite, results=None):
    """The evidence files for a suite (or "all"), sorted, as paths below results."""
    results = results or RESULTS
    folder = results / suite
    if not (folder / "output.xml").exists():
        raise EvidenceError(f"{folder / 'output.xml'} not found: did the tests run?")
    files = [f for f in folder.rglob("*")
             if f.is_file() and not f.name.startswith(".") and f.name not in OWN_FILES]
    health = results / "healthcheck.json"
    if health.exists():
        files.append(health)
    return sorted(files)


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def secret_values():
    """{name: value} of every secret that must never be uploaded (values too short to matter left out)."""
    found = {}
    path = lab_secrets.secrets_file()
    if path.exists():
        for key, value in json.loads(path.read_text(encoding="utf-8")).items():
            found[f"lab secrets file: {key}"] = value
    for name in SECRET_ENV:
        if os.environ.get(name):
            found[name] = os.environ[name]
    return {name: value for name, value in found.items() if isinstance(value, str) and len(value) >= MIN_SECRET_LENGTH}


def find_secrets(files, secrets):
    """[(file, secret name)] for every secret found in a file. Values are never returned or printed."""
    hits = []
    for path in files:
        data = Path(path).read_bytes()
        hits += [(path, name) for name, value in secrets.items() if value.encode("utf-8") in data]
    return hits


def git_commit():
    commit = os.environ.get("GIT_COMMIT")
    if commit:
        return commit
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def build_info(now=None):
    """Which build this is: from Jenkins' environment, or job "local" outside Jenkins."""
    return {
        "job": os.environ.get("JOB_NAME", "local"),
        "build": os.environ.get("BUILD_NUMBER", "0"),
        "build_url": os.environ.get("BUILD_URL", ""),
        "commit": git_commit(),
        "environment": os.environ.get("LAB_ENVIRONMENT", ""),
        "test_plan": os.environ.get("TEST_PLAN", ""),
        "time": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def _job_and_build(info):
    """The job name and build number, safe in an S3 key and a file name."""
    job = re.sub(r"[^A-Za-z0-9._-]+", "-", info["job"]).strip("-") or "job"
    build = re.sub(r"[^0-9A-Za-z]+", "", str(info["build"])) or "0"
    return job, build


def prefix(info):
    """The build's S3 folder, e.g. evidence/lab-all/2026/12/25/15-11ce2fe/."""
    job, build = _job_and_build(info)
    day = info["time"][:10].replace("-", "/")
    return f"evidence/{job}/{day}/{build}-{info['commit'][:7]}/"


def archive_name(info):
    """The zip's name, e.g. evidence-lab-all-15-11ce2fe.zip: it still says which build it is once downloaded."""
    job, build = _job_and_build(info)
    return f"evidence-{job}-{build}-{info['commit'][:7]}.zip"


def robot_totals(output_xml):
    """{"passed": n, "failed": n, "skipped": n} from a Robot output.xml."""
    total = ET.parse(output_xml).getroot().find("./statistics/total/stat")
    if total is None:
        return {"passed": 0, "failed": 0, "skipped": 0}
    return {"passed": int(total.get("pass", 0)), "failed": int(total.get("fail", 0)),
            "skipped": int(total.get("skip", 0))}


def xray_execution(suite, results=None):
    """The Test Execution this build published to Xray (results/<suite>/xray-result.json), or None."""
    result = (results or RESULTS) / suite / "xray-result.json"
    if not result.exists():
        return None
    return json.loads(result.read_text(encoding="utf-8")).get("testExecution") or None


def manifest(suite, files, info, folder, results=None):
    """The manifest: the build, its results, and every file with its size and SHA-256 hash."""
    results = results or RESULTS
    return {
        "schema": 1,
        "suite": suite,
        **info,
        "s3_prefix": folder,
        "archive": archive_name(info),
        "results": robot_totals(results / suite / "output.xml"),
        "xray_test_execution": xray_execution(suite, results),
        "files": [{"path": f.relative_to(results).as_posix(), "bytes": f.stat().st_size, "sha256": sha256(f)}
                  for f in files],
    }


def _zip_time(manifest):
    """The build's time as a zip entry time; the oldest a zip can hold when there is none."""
    numbers = [int(n) for n in re.findall(r"\d+", manifest.get("time", ""))[:6]]
    return tuple(numbers) if len(numbers) == 6 and numbers[0] >= 1980 else (1980, 1, 1, 0, 0, 0)


def make_archive(files, results, manifest):
    """
    The zip that is uploaded: every file at its path below results (all/log.html, healthcheck.json) and
    manifest.json at the top, compressed. Every entry carries the build's time, so the same files and manifest
    always make exactly the same zip (bytes and SHA-256).
    """
    stamp = _zip_time(manifest)
    entries = [(f.relative_to(results).as_posix(), f.read_bytes()) for f in files]
    entries.append((MANIFEST, json.dumps(manifest, indent=2).encode("utf-8")))
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in entries:
            entry = zipfile.ZipInfo(name, date_time=stamp)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16  # an ordinary readable file
            archive.writestr(entry, data)
    return buffer.getvalue()


def verify(path):
    """
    Checks downloaded evidence against its manifest. path: the build's zip, as downloaded from S3; or a folder
    holding manifest.json and any of the build's files (evidence from before the zip, or an unzipped one; the
    files in their folders, like all/log.html, or all side by side).
    Returns (ok, missing, wrong, extra) lists of paths; extra: files in the zip that the manifest does not list.
    """
    path = Path(path)
    if path.is_file():
        return _verify_zip(path)
    folder = path
    listed = json.loads((folder / MANIFEST).read_text(encoding="utf-8"))["files"]
    present = [f for f in folder.rglob("*") if f.is_file() and f.name != MANIFEST]
    ok, missing, wrong = [], [], []
    for entry in listed:
        path = folder / entry["path"]
        if not path.exists():
            same_name = [f for f in present if f.name == Path(entry["path"]).name]
            path = same_name[0] if len(same_name) == 1 else None
        if path is None:
            missing.append(entry["path"])
        elif sha256(path) == entry["sha256"]:
            ok.append(entry["path"])
        else:
            wrong.append(entry["path"])
    return ok, missing, wrong, []


def _verify_zip(path):
    if not zipfile.is_zipfile(path):
        raise EvidenceError(f"{path} is not a zip: give the downloaded evidence zip, or a folder with manifest.json")
    with zipfile.ZipFile(path) as archive:
        names = set(archive.namelist())
        if MANIFEST not in names:
            raise EvidenceError(f"{path.name} holds no {MANIFEST}: it is not a lab evidence zip")
        listed = json.loads(archive.read(MANIFEST).decode("utf-8"))["files"]
        ok, missing, wrong = [], [], []
        for entry in listed:
            if entry["path"] not in names:
                missing.append(entry["path"])
            elif hashlib.sha256(archive.read(entry["path"])).hexdigest() == entry["sha256"]:
                ok.append(entry["path"])
            else:
                wrong.append(entry["path"])
        extra = sorted(names - {entry["path"] for entry in listed} - {MANIFEST})
    return ok, missing, wrong, extra
