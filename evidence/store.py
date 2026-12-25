"""
The upload to S3. Each file is sent with its SHA-256 checksum, which S3 checks on arrival (a file damaged on the
way is refused) and returns; the manifest goes last, so a build folder with a manifest is complete. Afterwards a
delete is attempted, and must be refused: proof, on every build, that Jenkins' key cannot remove evidence.
"""

import base64
import hashlib
import json

from botocore.exceptions import BotoCoreError, ClientError

from evidence.bundle import MANIFEST, EvidenceError

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".xml": "application/xml",
    ".json": "application/json",
    ".log": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}
DELETE_CHECK = "delete-check"  # a key that never exists: deleting it must be refused, not done


def _put(s3, bucket, key, data, content_type):
    checksum = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
    try:
        response = s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType=content_type,
                                 ChecksumSHA256=checksum)
    except (ClientError, BotoCoreError) as error:
        raise EvidenceError(f"Upload of {key} failed: {error}") from error
    returned = response.get("ChecksumSHA256")
    if returned and returned != checksum:
        raise EvidenceError(f"S3 stored {key} with checksum {returned}, expected {checksum}")
    return len(data)


def upload(s3, bucket, folder, files, results, manifest):
    """Uploads the files (paths below results) and then the manifest into folder. Returns a summary."""
    total = 0
    for path in files:
        key = folder + path.relative_to(results).as_posix()
        total += _put(s3, bucket, key, path.read_bytes(), CONTENT_TYPES.get(path.suffix.lower(),
                                                                             "application/octet-stream"))
    data = json.dumps(manifest, indent=2).encode("utf-8")
    total += _put(s3, bucket, folder + MANIFEST, data, CONTENT_TYPES[".json"])
    return {"prefix": folder, "files": len(files) + 1, "bytes": total, "manifest": folder + MANIFEST}


def check_delete_refused(s3, bucket, folder):
    """Tries to delete a file in the build's folder: S3 must answer AccessDenied (the IAM policy's deny)."""
    try:
        s3.delete_object(Bucket=bucket, Key=folder + DELETE_CHECK)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code")
        if code == "AccessDenied":
            return
        raise EvidenceError(f"Delete check: expected AccessDenied, got {code}: {error}") from error
    raise EvidenceError("Delete check FAILED: S3 accepted a delete with the Jenkins key. Its policy must deny "
                        "deleting (infra/evidence-bucket.yaml, NeverDeleteEvidence): check the IAM user.")
