"""
ML's own history (design section 17): the telemetry of every build of a job, read once from its evidence and kept
as a snapshot whose name is its content's SHA-256, so the same data always has the same name and nothing is ever
overwritten. Evidence expires after 180 days; the snapshots are kept for two years.

    ml/datasets/<job>/<sha256>.json      a snapshot: every build's record, in build order
    ml/datasets/<job>/latest.json        which snapshot is the newest (the one object that is rewritten;
                                         the bucket's versioning keeps every earlier version)

Each record names the evidence it came from and that zip's SHA-256 (lineage), and holds the build's telemetry
document. A run reads the newest snapshot, then only the builds added since.

Locally, a folder of downloaded evidence zips (or unzipped build folders, or telemetry.json files) gives a dataset
the same way, without S3.
"""

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ml import store
from telemetry import read
from telemetry.contract import TelemetryError, check

SCHEMA = 1
PREFIX = "ml/datasets/"
KEPT = ("schema_version", "source", "build", "tests", "waits")


def build_number(doc):
    value = str(doc["build"].get("build", ""))
    return int(value) if value.isdigit() else 0


def record(doc, source, zip_sha256):
    """A dataset record: the build's telemetry and where it came from."""
    return {"source": source, "zip_sha256": zip_sha256, "origin": doc.get("origin", read.FROM_FILE),
            "telemetry": {k: doc[k] for k in KEPT}}


@dataclass
class Dataset:
    job: str
    records: list = field(default_factory=list)
    parent: str = None      # the snapshot this one extends
    created: str = ""

    def __post_init__(self):
        self.records = sorted(self.records, key=lambda r: build_number(r["telemetry"]))

    @property
    def docs(self):
        return [r["telemetry"] for r in self.records]

    @property
    def sources(self):
        return {r["source"] for r in self.records}

    @property
    def hash(self):
        """The snapshot's name: the SHA-256 of its records (not of when it was made)."""
        return store.sha256(store.canonical({"job": self.job, "records": self.records}))

    def to_json(self):
        return {"schema": SCHEMA, "job": self.job, "parent": self.parent, "created": self.created,
                "records": self.records}

    @classmethod
    def from_json(cls, obj):
        if obj.get("schema") != SCHEMA:
            raise TelemetryError(f"dataset schema {obj.get('schema')!r}, expected {SCHEMA}")
        return cls(obj["job"], obj["records"], obj.get("parent"), obj.get("created", ""))

    def extended(self, new_records):
        """A new snapshot: these records plus the new ones (a build already present is not added twice)."""
        known = {(r["telemetry"]["build"]["job"], r["telemetry"]["build"]["build"]) for r in self.records}
        fresh = [r for r in new_records
                 if (r["telemetry"]["build"]["job"], r["telemetry"]["build"]["build"]) not in known]
        return Dataset(self.job, self.records + fresh, self.hash if self.records else None, _now()), len(fresh)

    def find(self, build):
        return next((d for d in self.docs if str(d["build"]["build"]) == str(build)), None)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


# --- local: a folder of evidence ------------------------------------------------------------------

def from_folder(folder, job=None):
    """(dataset, skipped) from every evidence zip, unzipped build folder and telemetry.json below folder."""
    folder = Path(folder)
    records, skipped = [], []
    for path in sorted(folder.rglob("*.zip")):
        try:
            data = path.read_bytes()
            records.append(record(read.from_zip(data, str(path)), path.relative_to(folder).as_posix(),
                                  hashlib.sha256(data).hexdigest()))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((str(path), str(error)))
    for manifest in sorted(folder.rglob(read.MANIFEST)):
        try:
            doc = read.from_build_folder(manifest.parent)
            records.append(record(doc, manifest.parent.relative_to(folder).as_posix(), None))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((str(manifest.parent), str(error)))
    for path in sorted(folder.rglob("telemetry.json")):
        if (path.parent.parent / read.MANIFEST).exists():
            continue  # part of an unzipped build folder, read above
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
            check(doc)
            records.append(record(doc, path.relative_to(folder).as_posix(), None))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((str(path), str(error)))
    jobs = {r["telemetry"]["build"]["job"] for r in records}
    job = job or (sorted(jobs)[0] if len(jobs) == 1 else None)
    if job is None and records:
        raise TelemetryError(f"{folder} holds builds of several jobs ({', '.join(sorted(jobs))}): say which")
    chosen = [r for r in records if r["telemetry"]["build"]["job"] == job]
    dataset, _ = Dataset(job or "", []).extended(chosen)
    return dataset, skipped


# --- Jenkins: S3 ---------------------------------------------------------------------------------

def snapshot_key(job, digest):
    return f"{PREFIX}{job}/{digest}.json"


def latest_key(job):
    return f"{PREFIX}{job}/latest.json"


def load_latest(s3, bucket, job):
    """The newest snapshot of job, or an empty dataset."""
    pointer = store.get_json(s3, bucket, latest_key(job))
    if not pointer:
        return Dataset(job, [])
    obj = store.get_json(s3, bucket, pointer["key"])
    if obj is None:
        raise store.StoreError(f"{latest_key(job)} names {pointer['key']}, which is not there")
    dataset = Dataset.from_json(obj)
    if dataset.hash != pointer["hash"]:
        raise store.StoreError(f"{pointer['key']} does not match its hash: it was changed after it was written")
    return dataset


def new_evidence(s3, bucket, job, known):
    """(records, skipped) for the builds of job in evidence/ that are not in known (dataset sources)."""
    folders = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=f"evidence/{job}/"):
        for item in page.get("Contents", []):
            match = read.BUILD_KEY.match(item["Key"])
            if match:
                folders.setdefault(match.group(1), []).append(match.group(2))

    def get(key):
        return s3.get_object(Bucket=bucket, Key=key)["Body"].read()

    records, skipped = [], []
    for folder, names in sorted(folders.items()):
        zips = sorted(n for n in names if n.endswith(".zip") and "/" not in n)
        source = folder + zips[0] if zips else folder
        if source in known:
            continue
        try:
            if zips:
                data = get(source)
                records.append(record(read.from_zip(data, source), source, hashlib.sha256(data).hexdigest()))
            else:
                doc = read.from_files(lambda name, f=folder: get(f + name), set(names), folder)
                records.append(record(doc, source, None))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((source, str(error)))
    return records, skipped


def update_from_s3(s3, bucket, job):
    """
    (dataset, added, skipped): the newest snapshot plus any builds added to the evidence since. A new snapshot is
    written (and latest.json pointed at it) only when builds were added.
    """
    current = load_latest(s3, bucket, job)
    records, skipped = new_evidence(s3, bucket, job, current.sources)
    dataset, added = current.extended(records)
    if added:
        key = snapshot_key(job, dataset.hash)
        store.put_json(s3, bucket, key, dataset.to_json())
        store.put_json(s3, bucket, latest_key(job), {"key": key, "hash": dataset.hash, "builds": len(dataset.records),
                                                     "created": dataset.created})
    return (dataset if added else current), added, skipped


def describe(dataset):
    builds = [d["build"]["build"] for d in dataset.docs]
    span = f"builds {builds[0]} to {builds[-1]}" if builds else "no builds"
    return f"{dataset.job or '?'}: {len(builds)} builds ({span}), snapshot {dataset.hash[:12]}"


_SAFE = re.compile(r"^[A-Za-z0-9._-]+$")


def safe_job(job):
    """A job name used in an S3 key must be plain (letters, digits, . _ -)."""
    if not _SAFE.match(job or ""):
        raise TelemetryError(f"job name {job!r} cannot be used in a key")
    return job
