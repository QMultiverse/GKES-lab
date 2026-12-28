"""
Tests for the S3 evidence upload. S3 is replaced by botocore's Stubber, which checks every request against what
the test expects and answers as S3 would, so nothing is sent anywhere and no AWS account is needed.

    .venv\\Scripts\\python.exe -m pytest evidence\\tests\\test_evidence.py
"""

import base64
import hashlib
import io
import json
import shutil
import zipfile
from datetime import datetime, timezone

import boto3
import pytest
from botocore.stub import ANY, Stubber

from evidence import bundle, store
from evidence.__main__ import main
from evidence.bundle import EvidenceError

OUTPUT_XML = """<?xml version="1.0" encoding="UTF-8"?>
<robot><statistics><total><stat pass="5" fail="1" skip="2">All Tests</stat></total></statistics></robot>
"""

INFO = {"job": "lab-all", "build": "15", "build_url": "http://jenkins/job/lab-all/15/",
        "commit": "11ce2fe51bbb0000", "environment": "squad", "test_plan": "Regression",
        "time": "2026-12-25T15:30:00Z"}


def checksum(data):
    return base64.b64encode(hashlib.sha256(data).digest()).decode("ascii")


@pytest.fixture
def results(tmp_path):
    results = tmp_path / "results"
    all_dir = results / "all"
    all_dir.mkdir(parents=True)
    (all_dir / "output.xml").write_text(OUTPUT_XML, encoding="utf-8")
    (all_dir / "log.html").write_text("<html>log</html>", encoding="utf-8")
    (all_dir / "xray-result.json").write_text(json.dumps({"testExecution": "SCRUM-120"}), encoding="utf-8")
    (all_dir / ".pabotsuitenames").write_text("internal", encoding="utf-8")
    (all_dir / "evidence-preview.json").write_text("{}", encoding="utf-8")
    (results / "healthcheck.json").write_text("{}", encoding="utf-8")
    return results


@pytest.fixture
def s3():
    return boto3.client("s3", region_name="eu-west-2", aws_access_key_id="test", aws_secret_access_key="test")


@pytest.fixture
def stub(s3):
    return Stubber(s3)


# --- which files, the manifest, the folder ---


def test_collects_the_results_but_not_internal_or_own_files(results):
    names = [f.relative_to(results).as_posix() for f in bundle.collect("all", results)]
    assert names == ["all/log.html", "all/output.xml", "all/xray-result.json", "healthcheck.json"]


def test_no_output_xml_means_no_evidence(results):
    with pytest.raises(EvidenceError):
        bundle.collect("grpc", results)


def test_archive_name_says_which_build():
    assert bundle.archive_name(INFO) == "evidence-lab-all-15-11ce2fe.zip"
    assert bundle.archive_name(dict(INFO, job="folder/my job")) == "evidence-folder-my-job-15-11ce2fe.zip"


def test_prefix_is_job_date_build_and_commit():
    assert bundle.prefix(INFO) == "evidence/lab-all/2026/12/25/15-11ce2fe/"
    odd = dict(INFO, job="folder/my job", build="7")
    assert bundle.prefix(odd) == "evidence/folder-my-job/2026/12/25/7-11ce2fe/"


def test_build_info_outside_jenkins_is_local(monkeypatch):
    for name in ("JOB_NAME", "BUILD_NUMBER", "BUILD_URL"):
        monkeypatch.delenv(name, raising=False)
    info = bundle.build_info(datetime(2026, 12, 25, 9, 5, tzinfo=timezone.utc))
    assert (info["job"], info["build"], info["time"]) == ("local", "0", "2026-12-25T09:05:00Z")


def test_manifest_lists_every_file_with_its_hash_and_the_results(results):
    files = bundle.collect("all", results)
    m = bundle.manifest("all", files, INFO, "evidence/x/", results)
    assert m["results"] == {"passed": 5, "failed": 1, "skipped": 2}
    assert m["xray_test_execution"] == "SCRUM-120"
    assert m["archive"] == "evidence-lab-all-15-11ce2fe.zip"
    log = next(f for f in m["files"] if f["path"] == "all/log.html")
    assert log["sha256"] == hashlib.sha256(b"<html>log</html>").hexdigest()
    assert log["bytes"] == len(b"<html>log</html>")


# --- the secret scan ---


def test_finds_a_secret_without_returning_its_value(results):
    (results / "all" / "log.html").write_text("<html>token=s3cret-value-123</html>", encoding="utf-8")
    hits = bundle.find_secrets(bundle.collect("all", results), {"JIRA_API_TOKEN": "s3cret-value-123"})
    assert [(p.name, n) for p, n in hits] == [("log.html", "JIRA_API_TOKEN")]


def test_secret_values_come_from_the_secrets_file_and_jenkins_env(tmp_path, monkeypatch):
    secrets_file = tmp_path / "secrets.json"
    secrets_file.write_text(json.dumps({"elastic_password": "long-enough-value", "x": "short"}), encoding="utf-8")
    monkeypatch.setenv("LAB_SECRETS_FILE", str(secrets_file))
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-value-1")
    values = bundle.secret_values()
    assert values == {"lab secrets file: elastic_password": "long-enough-value",
                      "AWS_SECRET_ACCESS_KEY": "aws-secret-value-1"}


def test_preview_stops_when_a_file_holds_a_secret(results, tmp_path, monkeypatch, capsys):
    (results / "all" / "log.html").write_text("leaked: aws-secret-value-1", encoding="utf-8")
    monkeypatch.setattr(bundle, "RESULTS", results)
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-value-1")
    monkeypatch.setenv("LAB_SECRETS_FILE", str(tmp_path / "none.json"))
    assert main(["preview", "--suite", "all"]) == 1
    message = capsys.readouterr().err
    assert "AWS_SECRET_ACCESS_KEY" in message
    assert "aws-secret-value-1" not in message


# --- the upload ---


def expect_put(stub, key, data, content_type):
    stub.add_response("put_object", {"ChecksumSHA256": checksum(data)},
                      {"Bucket": "bkt", "Key": key, "Body": ANY, "ContentType": content_type,
                       "ChecksumSHA256": checksum(data)})


def archive(results):
    files = bundle.collect("all", results)
    m = bundle.manifest("all", files, INFO, "evidence/p/", results)
    return files, m, bundle.make_archive(files, results, m)


def test_the_zip_holds_every_file_at_its_path_and_the_manifest(results):
    files, m, data = archive(results)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["all/log.html", "all/output.xml", "all/xray-result.json",
                                        "healthcheck.json", "manifest.json"]
        assert z.read("all/log.html") == b"<html>log</html>"
        assert json.loads(z.read("manifest.json")) == m
        assert z.getinfo("all/log.html").compress_type == zipfile.ZIP_DEFLATED


def test_the_same_evidence_always_makes_the_same_zip(results):
    assert archive(results)[2] == archive(results)[2]


def test_uploads_one_zip_with_its_checksum(results, s3, stub):
    files, m, data = archive(results)
    expect_put(stub, "evidence/p/evidence-lab-all-15-11ce2fe.zip", data, "application/zip")
    with stub:
        summary = store.upload(s3, "bkt", "evidence/p/", m["archive"], data, len(files) + 1)
        stub.assert_no_pending_responses()
    assert summary["key"] == "evidence/p/evidence-lab-all-15-11ce2fe.zip"
    assert summary["files"] == 5
    assert summary["bytes"] == len(data)
    assert summary["sha256"] == hashlib.sha256(data).hexdigest()


def test_a_different_checksum_from_s3_fails_the_upload(s3, stub):
    stub.add_response("put_object", {"ChecksumSHA256": checksum(b"something else")})
    with stub, pytest.raises(EvidenceError):
        store.upload(s3, "bkt", "evidence/p/", "e.zip", b"zip bytes", 1)


def test_an_s3_error_fails_the_upload(s3, stub):
    stub.add_client_error("put_object", "AccessDenied", "Access Denied", 403)
    with stub, pytest.raises(EvidenceError, match="Upload of evidence/p/e.zip failed"):
        store.upload(s3, "bkt", "evidence/p/", "e.zip", b"zip bytes", 1)


# --- the delete check ---


def test_delete_refused_is_what_we_want(s3, stub):
    stub.add_client_error("delete_object", "AccessDenied", "Access Denied", 403,
                          expected_params={"Bucket": "bkt", "Key": "evidence/p/delete-check"})
    with stub:
        store.check_delete_refused(s3, "bkt", "evidence/p/")


def test_a_delete_that_works_fails_the_check(s3, stub):
    stub.add_response("delete_object", {})
    with stub, pytest.raises(EvidenceError, match="accepted a delete"):
        store.check_delete_refused(s3, "bkt", "evidence/p/")


def test_another_error_on_delete_is_reported(s3, stub):
    stub.add_client_error("delete_object", "NoSuchBucket", "missing", 404)
    with stub, pytest.raises(EvidenceError, match="expected AccessDenied, got NoSuchBucket"):
        store.check_delete_refused(s3, "bkt", "evidence/p/")


# --- the command line ---


def test_upload_refuses_outside_jenkins(monkeypatch):
    monkeypatch.delenv("BUILD_URL", raising=False)
    assert main(["upload", "--suite", "all"]) == 1


def test_upload_needs_the_bucket_settings(monkeypatch, capsys):
    monkeypatch.setenv("BUILD_URL", "http://jenkins/1/")
    monkeypatch.setenv("EVIDENCE_BUCKET", "")
    assert main(["upload", "--suite", "all"]) == 1
    assert "EVIDENCE_BUCKET" in capsys.readouterr().err


# --- checking downloaded evidence ---


def test_verify_finds_matching_changed_and_missing_files(results, tmp_path):
    files = bundle.collect("all", results)
    m = bundle.manifest("all", files, INFO, "evidence/p/", results)
    download = tmp_path / "download"
    download.mkdir()
    (download / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
    shutil.copy(results / "all" / "output.xml", download / "output.xml")  # side by side: found by name
    (download / "log.html").write_text("<html>edited</html>", encoding="utf-8")
    ok, missing, wrong, extra = bundle.verify(download)
    assert ok == ["all/output.xml"]
    assert wrong == ["all/log.html"]
    assert sorted(missing) == ["all/xray-result.json", "healthcheck.json"]
    assert extra == []


def test_verify_a_downloaded_zip(results, tmp_path):
    zip_path = tmp_path / "evidence.zip"
    zip_path.write_bytes(archive(results)[2])
    ok, missing, wrong, extra = bundle.verify(zip_path)
    assert sorted(ok) == ["all/log.html", "all/output.xml", "all/xray-result.json", "healthcheck.json"]
    assert (missing, wrong, extra) == ([], [], [])
    assert main(["verify", str(zip_path)]) == 0


def test_verify_finds_a_changed_or_added_file_in_a_zip(results, tmp_path):
    files, m, _ = archive(results)
    zip_path = tmp_path / "evidence.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("manifest.json", json.dumps(m))
        z.writestr("all/output.xml", (results / "all" / "output.xml").read_bytes())
        z.writestr("all/log.html", "<html>edited</html>")
        z.writestr("all/extra.html", "added later")
    ok, missing, wrong, extra = bundle.verify(zip_path)
    assert ok == ["all/output.xml"]
    assert wrong == ["all/log.html"]
    assert sorted(missing) == ["all/xray-result.json", "healthcheck.json"]
    assert extra == ["all/extra.html"]
    assert main(["verify", str(zip_path)]) == 1


def test_verify_refuses_a_zip_without_a_manifest(tmp_path):
    zip_path = tmp_path / "other.zip"
    with zipfile.ZipFile(zip_path, "w") as z:
        z.writestr("readme.txt", "not evidence")
    with pytest.raises(EvidenceError, match="holds no manifest.json"):
        bundle.verify(zip_path)


def test_preview_writes_the_zip_and_it_is_never_evidence_itself(results, tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "RESULTS", results)
    monkeypatch.setattr(bundle, "build_info", lambda *args, **kwargs: INFO)
    monkeypatch.setenv("LAB_SECRETS_FILE", str(tmp_path / "none.json"))
    assert main(["preview", "--suite", "all"]) == 0
    assert zipfile.is_zipfile(results / "all" / "evidence-preview.zip")
    names = [f.name for f in bundle.collect("all", results)]
    assert "evidence-preview.zip" not in names
