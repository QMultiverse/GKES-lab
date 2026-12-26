"""
Tests for the S3 evidence upload. S3 is replaced by botocore's Stubber, which checks every request against what
the test expects and answers as S3 would, so nothing is sent anywhere and no AWS account is needed.

    .venv\\Scripts\\python.exe -m unittest discover -s evidence\\tests -t .
"""

import base64
import hashlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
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

    def test_archive_name_says_which_build(self):
        self.assertEqual(bundle.archive_name(self.info), "evidence-lab-all-15-11ce2fe.zip")
        self.assertEqual(bundle.archive_name(dict(self.info, job="folder/my job")),
                         "evidence-folder-my-job-15-11ce2fe.zip")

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
        self.assertEqual(m["archive"], "evidence-lab-all-15-11ce2fe.zip")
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

    def archive(self):
        files = bundle.collect("all", self.results)
        m = bundle.manifest("all", files, self.info, "evidence/p/", self.results)
        return files, m, bundle.make_archive(files, self.results, m)

    def test_the_zip_holds_every_file_at_its_path_and_the_manifest(self):
        files, m, data = self.archive()
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            self.assertEqual(sorted(z.namelist()), ["all/log.html", "all/output.xml", "all/xray-result.json",
                                                    "healthcheck.json", "manifest.json"])
            self.assertEqual(z.read("all/log.html"), b"<html>log</html>")
            self.assertEqual(json.loads(z.read("manifest.json")), m)
            self.assertEqual(z.getinfo("all/log.html").compress_type, zipfile.ZIP_DEFLATED)

    def test_the_same_evidence_always_makes_the_same_zip(self):
        self.assertEqual(self.archive()[2], self.archive()[2])

    def test_uploads_one_zip_with_its_checksum(self):
        files, m, data = self.archive()
        self.expect_put("evidence/p/evidence-lab-all-15-11ce2fe.zip", data, "application/zip")
        with self.stub:
            summary = store.upload(self.s3, "bkt", "evidence/p/", m["archive"], data, len(files) + 1)
            self.stub.assert_no_pending_responses()
        self.assertEqual(summary["key"], "evidence/p/evidence-lab-all-15-11ce2fe.zip")
        self.assertEqual(summary["files"], 5)
        self.assertEqual(summary["bytes"], len(data))
        self.assertEqual(summary["sha256"], hashlib.sha256(data).hexdigest())

    def test_a_different_checksum_from_s3_fails_the_upload(self):
        self.stub.add_response("put_object", {"ChecksumSHA256": checksum(b"something else")})
        with self.stub, self.assertRaises(EvidenceError):
            store.upload(self.s3, "bkt", "evidence/p/", "e.zip", b"zip bytes", 1)

    def test_an_s3_error_fails_the_upload(self):
        self.stub.add_client_error("put_object", "AccessDenied", "Access Denied", 403)
        with self.stub, self.assertRaisesRegex(EvidenceError, "Upload of evidence/p/e.zip failed"):
            store.upload(self.s3, "bkt", "evidence/p/", "e.zip", b"zip bytes", 1)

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
        ok, missing, wrong, extra = bundle.verify(download)
        self.assertEqual(ok, ["all/output.xml"])
        self.assertEqual(wrong, ["all/log.html"])
        self.assertEqual(sorted(missing), ["all/xray-result.json", "healthcheck.json"])
        self.assertEqual(extra, [])

    def test_verify_a_downloaded_zip(self):
        zip_path = self.tmp / "evidence.zip"
        zip_path.write_bytes(self.archive()[2])
        ok, missing, wrong, extra = bundle.verify(zip_path)
        self.assertEqual(sorted(ok), ["all/log.html", "all/output.xml", "all/xray-result.json", "healthcheck.json"])
        self.assertEqual((missing, wrong, extra), ([], [], []))
        with mock.patch("sys.stdout"):
            self.assertEqual(main(["verify", str(zip_path)]), 0)

    def test_verify_finds_a_changed_or_added_file_in_a_zip(self):
        files, m, _ = self.archive()
        zip_path = self.tmp / "evidence.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("manifest.json", json.dumps(m))
            z.writestr("all/output.xml", (self.results / "all" / "output.xml").read_bytes())
            z.writestr("all/log.html", "<html>edited</html>")
            z.writestr("all/extra.html", "added later")
        ok, missing, wrong, extra = bundle.verify(zip_path)
        self.assertEqual(ok, ["all/output.xml"])
        self.assertEqual(wrong, ["all/log.html"])
        self.assertEqual(sorted(missing), ["all/xray-result.json", "healthcheck.json"])
        self.assertEqual(extra, ["all/extra.html"])
        with mock.patch("sys.stdout"):
            self.assertEqual(main(["verify", str(zip_path)]), 1)

    def test_verify_refuses_a_zip_without_a_manifest(self):
        zip_path = self.tmp / "other.zip"
        with zipfile.ZipFile(zip_path, "w") as z:
            z.writestr("readme.txt", "not evidence")
        with self.assertRaisesRegex(EvidenceError, "holds no manifest.json"):
            bundle.verify(zip_path)

    def test_preview_writes_the_zip_and_it_is_never_evidence_itself(self):
        with mock.patch.object(bundle, "RESULTS", self.results), \
                mock.patch.object(bundle, "build_info", return_value=self.info), \
                mock.patch.dict(os.environ, {"LAB_SECRETS_FILE": str(self.tmp / "none.json")}), \
                mock.patch("sys.stdout"):
            self.assertEqual(main(["preview", "--suite", "all"]), 0)
        self.assertTrue(zipfile.is_zipfile(self.results / "all" / "evidence-preview.zip"))
        names = [f.name for f in bundle.collect("all", self.results)]
        self.assertNotIn("evidence-preview.zip", names)


if __name__ == "__main__":
    unittest.main()
