"""
Build evidence in AWS S3: each Jenkins build's results, with a manifest that holds a SHA-256 hash of every file.

    bundle.py   which files, their hashes, the secret scan, the manifest, the S3 folder (prefix)
    store.py    the upload to S3 (checksums checked by S3) and the check that deleting is refused
    __main__    the command line: prefix | preview | upload | verify

The bucket and its rules are set up once by hand (infra/README.md). Only Jenkins uploads: on a developer
machine "upload" refuses, and "preview" shows what would be uploaded.
"""
