"""
Tests for the S3 evidence upload. S3 is replaced by botocore's Stubber, which checks every request against what
the test expects and answers as S3 would, so nothing is sent anywhere and no AWS account is needed.

    .venv\\Scripts\\python.exe -m unittest discover -s evidence\\tests -t .
"""

import base64
import hashlib
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import boto3
from botocore.stub import ANY, Stubber

from evidence import bundle, store
from evidence.__main__ import main
from evidence.bundle import EvidenceError

OUTPUT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<robot><statistics><total><stat pass="5" fail="1" skip="2">All Tests</stat></total></statistics></robot>
"""


def checksum(data):
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


class EvidenceTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.results = self.tmp / "results"
        all_dir = self.results / "all"
        all_dir.mkdir(parents=True)
        (all_dir / "output.xml").write_text(OUTPUT_XML, encoding="utf-8")
        (all_dir / "log.html").write_text("<html>log</html>", encoding="utf-8")
        (all_dir / "xray-result.json").write_text(json.dumps({"testExecution": "SCRUM-120"}), encoding="utf-8")
        (all_dir / ".pabotsuitenames").write_text("internal", encoding="utf-8")
        (all_dir / "evidence-preview.json").write_text("{}", encoding="utf-8")
        (self.results / "healthcheck.json").write_text("{}", encoding="utf-8")
        self.info = {"job": "lab-all", "build": "15", "build_url": "http://jenkins/job/lab-all/15/",
                     "commit": "11ce2fe51bbb0000", "environment": "squad", "test_plan": "Regression",
                     "time": "2026-12-25T15:30:00Z"}
        self.s3 = boto3.client("s3", region_name="eu-west-2", aws_access_key_id="test", aws_secret_access_key="test")
        self.stub = Stubber(self.s3)

    # --- which files, the manifest, the folder ---

    def test_collects_the_results_but_not_internal_or_own_files(self):
        names = [f.relative_to(self.results).as_posix() for f in bundle.collect("all", self.results)]
        self.assertEqual(names, ["all/log.html", "all/output.xml", "all/xray-result.json", "healthcheck.json"])

    def test_no_output_xml_means_no_evidence(self):
        with self.assertRaises(EvidenceError):
            bundle.collect("grpc", self.results)

    def test_prefix_is_job_date_build_and_commit(self):
        self.assertEqual(bundle.prefix(self.info), "evidence/lab-all/2026/12/25/15-11ce2fe/")
        odd = dict(self.info, job="folder/my job", build="7")
        self.assertEqual(bundle.prefix(odd), "evidence/folder-my-job/2026/12/25/7-11ce2fe/")

    def test_build_info_outside_jenkins_is_local(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in ("JOB_NAME", "BUILD_NUMBER", "BUILD_URL"):
                os.environ.pop(name, None)
            info = bundle.build_info(datetime(2026, 12, 25, 9, 5, tzinfo=timezone.utc))
        self.assertEqual((info["job"], info["build"], info["time"]), ("local", "0", "2026-12-25T09:05:00Z"))

    def test_manifest_lists_every_file_with_its_hash_and_the_results(self):
        files = bundle.collect("all", self.results)
        m = bundle.manifest("all", files, self.info, "evidence/x/", self.results)
        self.assertEqual(m["results"], {"passed": 5, "failed": 1, "skipped": 2})
        self.assertEqual(m["xray_test_execution"], "SCRUM-120")
        log = next(f for f in m["files"] if f["path"] == "all/log.html")
        self.assertEqual(log["sha256"], hashlib.sha256(b"<html>log</html>").hexdigest())
        self.assertEqual(log["bytes"], len(b"<html>log</html>"))

    # --- the secret scan ---

    def test_finds_a_secret_without_returning_its_value(self):
        (self.results / "all" / "log.html").write_text("<html>token=s3cret-value-123</html>", encoding="utf-8")
        hits = bundle.find_secrets(bundle.collect("all", self.results), {"JIRA_API_TOKEN": "s3cret-value-123"})
        self.assertEqual([(p.name, n) for p, n in hits], [("log.html", "JIRA_API_TOKEN")])

    def test_secret_values_come_from_the_secrets_file_and_jenkins_env(self):
        secrets_file = self.tmp / "secrets.json"
        secrets_file.write_text(json.dumps({"elastic_password": "long-enough-value", "x": "short"}), encoding="utf-8")
        with mock.patch.dict(os.environ, {"LAB_SECRETS_FILE": str(secrets_file),
                                          "AWS_SECRET_ACCESS_KEY": "aws-secret-value-1"}):
            values = bundle.secret_values()
        self.assertEqual(values, {"lab secrets file: elastic_password": "long-enough-value",
                                  "AWS_SECRET_ACCESS_KEY": "aws-secret-value-1"})

    def test_preview_stops_when_a_file_holds_a_secret(self):
        (self.results / "all" / "log.html").write_text("leaked: aws-secret-value-1", encoding="utf-8")
        with mock.patch.object(bundle, "RESULTS", self.results), \
                mock.patch.dict(os.environ, {"AWS_SECRET_ACCESS_KEY": "aws-secret-value-1",
                                             "LAB_SECRETS_FILE": str(self.tmp / "none.json")}), \
                mock.patch("sys.stderr") as err:
            self.assertEqual(main(["preview", "--suite", "all"]), 1)
        message = "".join(call.args[0] for call in err.write.call_args_list)
        self.assertIn("AWS_SECRET_ACCESS_KEY", message)
        self.assertNotIn("aws-secret-value-1", message)

    # --- the upload ---

    def expect_put(self, key, data, content_type):
        self.stub.add_response("put_object", {"ChecksumSHA256": checksum(data)},
                               {"Bucket": "bkt", "Key": key, "Body": ANY, "ContentType": content_type,
                                "ChecksumSHA256": checksum(data)})

    def test_uploads_every_file_with_its_checksum_and_the_manifest_last(self):
        files = bundle.collect("all", self.results)
        m = bundle.manifest("all", files, self.info, "evidence/p/", self.results)
        for f in files:
            types = {".html": "text/html; charset=utf-8", ".xml": "application/xml", ".json": "application/json"}
            self.expect_put("evidence/p/" + f.relative_to(self.results).as_posix(), f.read_bytes(), types[f.suffix])
        self.expect_put("evidence/p/manifest.json", json.dumps(m, indent=2).encode("utf-8"), "application/json")
        with self.stub:
            summary = store.upload(self.s3, "bkt", "evidence/p/", files, self.results, m)
            self.stub.assert_no_pending_responses()
        self.assertEqual(summary["files"], 5)
        self.assertEqual(summary["manifest"], "evidence/p/manifest.json")

    def test_a_different_checksum_from_s3_fails_the_upload(self):
        f = self.results / "healthcheck.json"
        self.stub.add_response("put_object", {"ChecksumSHA256": checksum(b"something else")})
        with self.stub, self.assertRaises(EvidenceError):
            store.upload(self.s3, "bkt", "evidence/p/", [f], self.results, {})

    def test_an_s3_error_fails_the_upload(self):
        self.stub.add_client_error("put_object", "AccessDenied", "Access Denied", 403)
        with self.stub, self.assertRaisesRegex(EvidenceError, "Upload of evidence/p/healthcheck.json failed"):
            store.upload(self.s3, "bkt", "evidence/p/", [self.results / "healthcheck.json"], self.results, {})

    # --- the delete check ---

    def test_delete_refused_is_what_we_want(self):
        self.stub.add_client_error("delete_object", "AccessDenied", "Access Denied", 403,
                                   expected_params={"Bucket": "bkt", "Key": "evidence/p/delete-check"})
        with self.stub:
            store.check_delete_refused(self.s3, "bkt", "evidence/p/")

    def test_a_delete_that_works_fails_the_check(self):
        self.stub.add_response("delete_object", {})
        with self.stub, self.assertRaisesRegex(EvidenceError, "accepted a delete"):
            store.check_delete_refused(self.s3, "bkt", "evidence/p/")

    def test_another_error_on_delete_is_reported(self):
        self.stub.add_client_error("delete_object", "NoSuchBucket", "missing", 404)
        with self.stub, self.assertRaisesRegex(EvidenceError, "expected AccessDenied, got NoSuchBucket"):
            store.check_delete_refused(self.s3, "bkt", "evidence/p/")

    # --- the command line ---

    def test_upload_refuses_outside_jenkins(self):
        with mock.patch.dict(os.environ, {}, clear=False), mock.patch("sys.stderr"):
            os.environ.pop("BUILD_URL", None)
            self.assertEqual(main(["upload", "--suite", "all"]), 1)

    def test_upload_needs_the_bucket_settings(self):
        with mock.patch.dict(os.environ, {"BUILD_URL": "http://jenkins/1/", "EVIDENCE_BUCKET": ""}), \
                mock.patch("sys.stderr") as err:
            self.assertEqual(main(["upload", "--suite", "all"]), 1)
        self.assertIn("EVIDENCE_BUCKET", "".join(c.args[0] for c in err.write.call_args_list))

    # --- checking downloaded evidence ---

    def test_verify_finds_matching_changed_and_missing_files(self):
        files = bundle.collect("all", self.results)
        m = bundle.manifest("all", files, self.info, "evidence/p/", self.results)
        download = self.tmp / "download"
        download.mkdir()
        (download / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        shutil.copy(self.results / "all" / "output.xml", download / "output.xml")  # side by side: found by name
        (download / "log.html").write_text("<html>edited</html>", encoding="utf-8")
        ok, missing, wrong = bundle.verify(download)
        self.assertEqual(ok, ["all/output.xml"])
        self.assertEqual(wrong, ["all/log.html"])
        self.assertEqual(sorted(missing), ["all/xray-result.json", "healthcheck.json"])


if __name__ == "__main__":
    unittest.main()
