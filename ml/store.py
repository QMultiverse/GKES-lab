"""
The ml/ area of the evidence bucket: JSON objects written with their SHA-256 checksum, which S3 checks on arrival,
and read back. Jenkins' key may add, read and list ml/*; like evidence, nothing here can be deleted
(infra/evidence-bucket.yaml). Local runs never write: only Jenkins does.
"""

import base64
import hashlib
import json

from botocore.exceptions import BotoCoreError, ClientError

PREFIX = "ml/"


class StoreError(Exception):
    """The ml/ area could not be read or written."""


def canonical(obj):
    """obj as compact, key-sorted UTF-8 JSON: the same content always gives the same bytes (and hash)."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def put_json(s3, bucket, key, obj):
    """Writes obj to key (which must be below ml/); returns the stored bytes' SHA-256."""
    if not key.startswith(PREFIX):
        raise StoreError(f"{key}: ML writes only below {PREFIX}")
    data = canonical(obj)
    checksum = base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")
    try:
        response = s3.put_object(Bucket=bucket, Key=key, Body=data, ContentType="application/json",
                                 ChecksumSHA256=checksum)
    except (ClientError, BotoCoreError) as error:
        raise StoreError(f"Writing {key} failed: {error}") from error
    returned = response.get("ChecksumSHA256")
    if returned and returned != checksum:
        raise StoreError(f"S3 stored {key} with checksum {returned}, expected {checksum}")
    return sha256(data)


def get_json(s3, bucket, key):
    """The JSON object at key, or None when there is none."""
    try:
        body = s3.get_object(Bucket=bucket, Key=key)["Body"].read()
    except ClientError as error:
        if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            return None
        raise StoreError(f"Reading {key} failed: {error}") from error
    except BotoCoreError as error:
        raise StoreError(f"Reading {key} failed: {error}") from error
    return json.loads(body.decode("utf-8"))
