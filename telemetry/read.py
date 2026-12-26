"""
Telemetry from evidence, as pandas tables, for observability (stage 2), machine learning (stage 3) and people:

    data = read.from_folder(r"C:\\Users\\<you>\\Downloads\\evidence")     zips (and unzipped build folders)
    data = read.from_s3(s3, bucket, "evidence/lab-all/")                in Jenkins, which has the AWS key
    data.tests, data.waits, data.builds                                  pandas DataFrames

Every build in the bucket can be read: one without telemetry.json (from before it existed, or uploaded file by
file before the zip) is rebuilt from its output.xml and manifest.json, by the same code. builds.origin says
which. Reads evidence/ only, which Jenkins' key may already read; nothing is written.
"""

import io
import json
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from telemetry.build import FILE_NAME, from_output_xml
from telemetry.contract import TelemetryError, check

MANIFEST = "manifest.json"
FROM_FILE = "telemetry.json"
REBUILT = "rebuilt from output.xml"
# evidence/<job>/<yyyy>/<mm>/<dd>/<build>-<commit>/<file>: (the build's folder, the file's path in it)
BUILD_KEY = re.compile(r"^(evidence/[^/]+/\d{4}/\d{2}/\d{2}/[^/]+/)(.+)$")


@dataclass
class Telemetry:
    tests: "object"   # pandas DataFrames
    waits: "object"
    builds: "object"
    skipped: list     # (source, reason) for evidence that could not be read


def _pick(names, file_name):
    """The suite's file in a list of evidence paths (all/telemetry.json, grpc/output.xml, ...), or None."""
    found = sorted(n for n in names if PurePosixPath(n).name == file_name and len(PurePosixPath(n).parts) == 2)
    return found[0] if found else None


def from_files(read, names, where):
    """A build's telemetry document from its evidence files; read(name) returns a file's bytes."""
    telemetry = _pick(names, FILE_NAME)
    if telemetry:
        doc = json.loads(read(telemetry).decode("utf-8"))
        check(doc)
        doc["origin"] = FROM_FILE
        return doc
    output = _pick(names, "output.xml")
    if not output or MANIFEST not in names:
        raise TelemetryError(f"{where}: neither telemetry.json nor output.xml with manifest.json")
    manifest = json.loads(read(MANIFEST).decode("utf-8"))
    doc = from_output_xml(read(output), output, manifest, manifest.get("xray_test_execution"))
    check(doc)
    doc["origin"] = REBUILT
    return doc


def from_zip(data, where="zip"):
    """A build's telemetry document from its evidence zip (a path, or the zip's bytes)."""
    source = io.BytesIO(data) if isinstance(data, bytes) else data
    try:
        with zipfile.ZipFile(source) as archive:
            return from_files(archive.read, set(archive.namelist()), where)
    except zipfile.BadZipFile as error:
        raise TelemetryError(f"{where}: not a zip ({error})") from error


def from_build_folder(folder):
    """A build's telemetry document from an unzipped build folder (manifest.json and <suite>/...)."""
    folder = Path(folder)
    names = {f.relative_to(folder).as_posix() for f in folder.rglob("*") if f.is_file()}
    return from_files(lambda name: (folder / name).read_bytes(), names, str(folder))


def frames(docs, skipped=None):
    """The three pandas tables from telemetry documents; tests and waits carry the build's job, build and commit."""
    import pandas as pd  # here, so building telemetry does not need pandas

    tests, waits, builds = [], [], []
    for doc in docs:
        b = doc["build"]
        keys = {"job": b["job"], "build": b["build"], "commit": b["commit"], "build_time": b["build_time"]}
        tests += [{**keys, **t} for t in doc["tests"]]
        waits += [{**keys, **w} for w in doc["waits"]]
        builds.append({**b, "origin": doc.get("origin", FROM_FILE), "output_xml_sha256": doc["source"]["sha256"]})
    return Telemetry(pd.DataFrame(tests), pd.DataFrame(waits), pd.DataFrame(builds), skipped or [])


def documents_from_folder(folder):
    """(documents, skipped) for every evidence zip and unzipped build folder below folder."""
    folder = Path(folder)
    docs, skipped = [], []
    for path in sorted(folder.rglob("*.zip")):
        try:
            docs.append(from_zip(path, str(path)))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((str(path), str(error)))
    for manifest in sorted(folder.rglob(MANIFEST)):
        try:
            docs.append(from_build_folder(manifest.parent))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((str(manifest.parent), str(error)))
    return docs, skipped


def from_folder(folder):
    return frames(*documents_from_folder(folder))


def documents_from_s3(s3, bucket, prefix="evidence/"):
    """(documents, skipped) for every build below prefix in the bucket: its zip, or its files from before the zip."""
    folders = {}
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
        for item in page.get("Contents", []):
            match = BUILD_KEY.match(item["Key"])
            if match:
                folders.setdefault(match.group(1), []).append(match.group(2))

    def get(key):
        return s3.get_object(Bucket=bucket, Key=key)["Body"].read()

    docs, skipped = [], []
    for folder, names in sorted(folders.items()):
        zips = [n for n in names if n.endswith(".zip") and "/" not in n]
        try:
            if zips:
                docs.append(from_zip(get(folder + zips[0]), folder + zips[0]))
            else:
                docs.append(from_files(lambda name, f=folder: get(f + name), set(names), folder))
        except (TelemetryError, ValueError, KeyError) as error:
            skipped.append((folder, str(error)))
    return docs, skipped


def from_s3(s3, bucket, prefix="evidence/"):
    return frames(*documents_from_s3(s3, bucket, prefix))
