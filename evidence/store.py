"""
The upload to S3: the build's evidence zip, in one request, sent with its SHA-256 checksum, which S3 checks on
arrival (a zip damaged on the way is refused) and returns. One object either arrives whole or not at all, so a
build folder never holds half its evidence. Afterwards a delete is attempted, and must be refused: proof, on every
build, that Jenkins' key cannot remove evidence.
"""

import base64
import hashlib

from botocore.exceptions import BotoCoreError, ClientError

from evidence.bundle import EvidenceError

ZIP_CONTENT_TYPE = "application/zip"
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


def upload(s3, bucket, folder, name, data, files):
    """
    Uploads the evidence zip (data, made by bundle.make_archive) as folder + name. files: how many files it
    holds. Returns a summary, with the zip's SHA-256 (hex) to compare a download against.
    """
    key = folder + name
    _put(s3, bucket, key, data, ZIP_CONTENT_TYPE)
    return {"prefix": folder, "key": key, "archive": name, "files": files, "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}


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
