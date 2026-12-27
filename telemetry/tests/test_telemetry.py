"""
Tests for build telemetry. S3 is replaced by botocore's Stubber, so nothing is sent anywhere.

    .venv\\Scripts\\python.exe -m unittest discover -s telemetry\\tests -t .
"""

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
from botocore.response import StreamingBody
from botocore.stub import Stubber

from evidence import bundle
from telemetry import build, read
from telemetry.__main__ import main
from telemetry.contract import TelemetryError, check, problems

LONG = "x" * 600
OUTPUT_XML = f"""<?xml version="1.0" encoding="UTF-8"?>
<robot generator="Rebot 7.5.1 (Python 3.13.1 on win32)" generated="2026-12-26T10:05:00" rpa="false" schemaversion="5">
<suite id="s1" name="Lab">
 <suite id="s1-s1" name="Kafka pipeline">
  <suite id="s1-s1-s1" name="Kafka Tests" source="kafka.robot">
   <test id="s1-s1-s1-t1" name="TC001: Delivered" line="1">
    <kw name="Verify Messages In Elasticsearch" owner="kafka_es">
     <kw name="Wait For Kafka Messages In Elasticsearch" owner="ElasticsearchVerificationLibrary">
      <msg time="2026-12-26T10:00:01" level="INFO">Found 0 messages, waiting for 1...</msg>
      <msg time="2026-12-26T10:00:03" level="INFO">Found 1 messages in Elasticsearch (expected: 1)</msg>
      <status status="PASS" start="2026-12-26T10:00:01.000000" elapsed="2.5"/>
     </kw>
     <status status="PASS" start="2026-12-26T10:00:01.000000" elapsed="2.6"/>
    </kw>
    <tag>SCRUM-1</tag><tag>kafka</tag><tag>smoke</tag>
    <status status="PASS" start="2026-12-26T10:00:00.000000" elapsed="3.0"/>
   </test>
   <test id="s1-s1-s1-t2" name="TC002: Times out" line="9">
    <kw name="Wait Until Keyword Succeeds" owner="BuiltIn">
     <kw name="Index Exists" owner="es"><status status="FAIL" start="2026-12-26T10:00:04.000000" elapsed="0.1"/></kw>
     <kw name="Index Exists" owner="es"><status status="FAIL" start="2026-12-26T10:00:06.000000" elapsed="0.1"/></kw>
     <kw name="Index Exists" owner="es"><status status="FAIL" start="2026-12-26T10:00:08.000000" elapsed="0.1"/></kw>
     <status status="FAIL" start="2026-12-26T10:00:04.000000" elapsed="6.0"/>
    </kw>
    <tag>kafka</tag>
    <status status="FAIL" start="2026-12-26T10:00:04.000000" elapsed="6.1">{LONG}</status>
   </test>
   <test id="s1-s1-s1-t3" name="TC003: Skipped" line="20">
    <tag>SCRUM-3</tag>
    <status status="SKIP" start="2026-12-26T10:00:11.000000" elapsed="0.0">Not this time</status>
   </test>
   <status status="FAIL" start="2026-12-26T10:00:00.000000" elapsed="11.0"/>
  </suite>
  <status status="FAIL" start="2026-12-26T10:00:00.000000" elapsed="11.2"/>
 </suite>
 <suite id="s1-s2" name="End to end">
  <suite id="s1-s2-s1" name="Flow Tests" source="flow.robot">
   <test id="s1-s2-s1-t1" name="TC001: Employee event" line="1">
    <kw name="Wait For Employee Event" owner="e2e">
     <kw name="Wait For Kafka Messages In Elasticsearch" owner="ElasticsearchVerificationLibrary">
      <status status="PASS" start="2026-12-26T10:00:12.000000" elapsed="0.4"/>
     </kw>
     <status status="PASS" start="2026-12-26T10:00:12.000000" elapsed="0.5"/>
    </kw>
    <tag>SCRUM-4</tag>
    <status status="PASS" start="2026-12-26T10:00:12.000000" elapsed="0.6"/>
   </test>
   <status status="PASS" start="2026-12-26T10:00:12.000000" elapsed="0.7"/>
  </suite>
  <status status="PASS" start="2026-12-26T10:00:12.000000" elapsed="0.8"/>
 </suite>
 <status status="FAIL" elapsed="12.5"/>
</suite>
<statistics><total><stat pass="2" fail="1" skip="1">All Tests</stat></total></statistics>
<errors/>
</robot>
"""
INFO = {"job": "lab-all", "build": "20", "commit": "abcdef1234567890", "environment": "squad",
        "test_plan": "Regression", "time": "2026-12-26T10:06:00Z"}


def utc(local):
    return datetime.fromisoformat(local).astimezone(timezone.utc).isoformat(timespec="milliseconds") \
        .replace("+00:00", "Z")


class TelemetryTest(unittest.TestCase):

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.results = self.tmp / "results"
        (self.results / "all").mkdir(parents=True)
        (self.results / "all" / "output.xml").write_text(OUTPUT_XML, encoding="utf-8")
        (self.results / "all" / "xray-result.json").write_text(json.dumps({"testExecution": "SCRUM-130"}),
                                                               encoding="utf-8")
        env = mock.patch.dict(os.environ, {"XRAY_PROJECT_KEY": "SCRUM", "PARALLEL_TESTS": "4"})
        env.start()
        self.addCleanup(env.stop)
        # No Prometheus in unit tests: the snapshot has its own (test_observability.py)
        no_prometheus = mock.patch("telemetry.snapshot.take", return_value=(None, "no Prometheus in tests"))
        no_prometheus.start()
        self.addCleanup(no_prometheus.stop)
        self.doc = build.from_output_xml(OUTPUT_XML.encode("utf-8"), "all/output.xml", INFO, "SCRUM-130", 4)

    def entry(self, test_id):
        return next(t for t in self.doc["tests"] if t["test_id"] == test_id)

    # --- the tests table ---

    def test_one_entry_per_test_with_its_suite_key_and_tags(self):
        self.assertEqual([t["test_id"] for t in self.doc["tests"]],
                         ["s1-s1-s1-t1", "s1-s1-s1-t2", "s1-s1-s1-t3", "s1-s2-s1-t1"])
        first = self.entry("s1-s1-s1-t1")
        self.assertEqual((first["suite"], first["xray_key"], first["tags"]), ("Kafka pipeline", "SCRUM-1",
                                                                             ["kafka", "smoke"]))
        self.assertEqual((first["status"], first["elapsed_s"], first["failure"]), ("PASS", 3.0, None))
        self.assertEqual(first["started"], utc("2026-12-26T10:00:00.000000"))
        self.assertEqual(self.entry("s1-s2-s1-t1")["suite"], "End to end")

    def test_a_failure_is_kept_short_and_a_test_without_key_has_none(self):
        failed = self.entry("s1-s1-s1-t2")
        self.assertEqual((failed["status"], failed["xray_key"]), ("FAIL", None))
        self.assertEqual(len(failed["failure"]), build.FAILURE_CHARS)
        self.assertEqual(self.entry("s1-s1-s1-t3")["failure"], "Not this time")

    def test_a_single_suite_run_is_named_by_its_top_suite(self):
        single = """<robot generator="Robot 7.5.1 (Python 3.13.1 on win32)" schemaversion="5">
<suite id="s1" name="gRPC service">
 <suite id="s1-s1" name="Grpc Employee Tests" source="grpc.robot">
  <test id="s1-s1-t1" name="TC001: Connect"><tag>SCRUM-20</tag>
   <status status="PASS" start="2026-12-26T10:00:00.000000" elapsed="0.1"/></test>
  <status status="PASS" start="2026-12-26T10:00:00.000000" elapsed="0.2"/>
 </suite>
 <status status="PASS" start="2026-12-26T10:00:00.000000" elapsed="0.3"/>
</suite>
<statistics><total><stat pass="1" fail="0" skip="0">All Tests</stat></total></statistics>
</robot>"""
        doc = build.from_output_xml(single.encode("utf-8"), "grpc/output.xml", INFO)
        self.assertEqual(doc["tests"][0]["suite"], "gRPC service")
        self.assertEqual(doc["build"]["suite_elapsed"], {"gRPC service": 0.3})
        self.assertEqual(problems(doc), [])

    # --- the waits table ---

    def test_only_the_innermost_wait_is_measured_with_its_caller(self):
        waits = [(w["test_id"], w["keyword"], w["parent_keyword"]) for w in self.doc["waits"]]
        self.assertEqual(waits, [
            ("s1-s1-s1-t1", "Wait For Kafka Messages In Elasticsearch", "Verify Messages In Elasticsearch"),
            ("s1-s1-s1-t2", "Wait Until Keyword Succeeds", None),
            ("s1-s2-s1-t1", "Wait For Kafka Messages In Elasticsearch", "Wait For Employee Event")])

    def test_polls_count_waiting_messages_or_retry_attempts(self):
        delivered, retried, e2e = self.doc["waits"]
        self.assertEqual((delivered["polls"], delivered["elapsed_s"], delivered["xray_key"]), (2, 2.5, "SCRUM-1"))
        self.assertEqual((retried["polls"], retried["status"]), (3, "FAIL"))
        self.assertEqual((e2e["polls"], e2e["elapsed_s"]), (1, 0.4))

    # --- the build ---

    def test_build_totals_suites_and_identity(self):
        b = self.doc["build"]
        self.assertEqual((b["passed"], b["failed"], b["skipped"], b["elapsed_s"]), (2, 1, 1, 12.5))
        self.assertEqual(b["suite_elapsed"], {"Kafka pipeline": 11.2, "End to end": 0.8})
        self.assertEqual((b["job"], b["build"], b["commit"], b["build_time"]),
                         ("lab-all", "20", "abcdef1234567890", "2026-12-26T10:06:00Z"))
        self.assertEqual((b["parallel_tests"], b["xray_test_execution"], b["robot_version"]), (4, "SCRUM-130",
                                                                                               "7.5.1"))
        self.assertIsNone(b["service_metrics"])

    def test_a_merged_report_starts_at_its_first_test(self):
        self.assertEqual(self.doc["build"]["started"], utc("2026-12-26T10:00:00.000000"))

    def test_source_names_the_output_xml_and_its_hash(self):
        self.assertEqual(self.doc["source"], {"output_xml": "all/output.xml",
                                              "sha256": hashlib.sha256(OUTPUT_XML.encode("utf-8")).hexdigest()})

    def test_invalid_xml_is_refused(self):
        with self.assertRaisesRegex(TelemetryError, "not valid XML"):
            build.from_output_xml(b"<robot", "all/output.xml", INFO)

    # --- the contract ---

    def test_the_document_meets_the_contract(self):
        self.assertEqual(problems(self.doc), [])

    def test_each_contract_rule(self):
        cases = {
            "build: passed is missing": lambda d: d["build"].pop("passed"),
            "build: elapsed_s has type str": lambda d: d["build"].update(elapsed_s="12"),
            "build: failed has type bool": lambda d: d["build"].update(failed=True),
            "is not PASS, FAIL or SKIP": lambda d: d["tests"][0].update(status="OK"),
            "elapsed_s is negative": lambda d: d["waits"][0].update(elapsed_s=-1),
            "is not a key of the Jira project": lambda d: d["tests"][0].update(xray_key="OTHER-1"),
            "but the build's total passed is 2": lambda d: d["tests"].pop(0),
            "schema_version is 3": lambda d: d.update(schema_version=3),
            "host.free_memory_mb must be": lambda d: d["build"].update(host={
                "sampled": "2026-12-26T10:00:00Z", "cpu_count": 8, "free_memory_mb": -1, "total_memory_mb": 16000,
                "memory_load_pct": 50}),
            "build: mutant has type int": lambda d: d["build"].update(mutant=3),
            "source must name": lambda d: d["source"].update(sha256="short"),
        }
        for expected, breaks in cases.items():
            doc = json.loads(json.dumps(self.doc))
            breaks(doc)
            with self.subTest(expected), self.assertRaisesRegex(TelemetryError, expected):
                check(doc)

    # --- writing it ---

    def write(self):
        with mock.patch.object(bundle, "build_info", return_value=INFO):
            return build.write("all", self.results)

    def test_write_puts_telemetry_next_to_the_results(self):
        path, doc, note = self.write()
        self.assertEqual(note, "no Prometheus in tests")
        self.assertEqual(path, self.results / "all" / "telemetry.json")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), doc)
        self.assertEqual(doc["build"]["xray_test_execution"], "SCRUM-130")

    def test_nothing_is_written_and_an_old_file_removed_when_the_contract_breaks(self):
        old = self.results / "all" / "telemetry.json"
        old.write_text("{}", encoding="utf-8")
        (self.results / "all" / "output.xml").write_text(OUTPUT_XML.replace('pass="2"', 'pass="5"'),
                                                         encoding="utf-8")
        with self.assertRaisesRegex(TelemetryError, "total passed is 5"):
            self.write()
        self.assertFalse(old.exists())

    def test_no_output_means_no_telemetry(self):
        (self.results / "all" / "output.xml").unlink()
        with self.assertRaisesRegex(TelemetryError, "did the tests run"):
            self.write()

    def test_the_evidence_zips_and_lists_the_telemetry(self):
        self.write()
        files = bundle.collect("all", self.results)
        self.assertIn("all/telemetry.json", [f.relative_to(self.results).as_posix() for f in files])
        manifest = bundle.manifest("all", files, dict(INFO, build_url=""), "evidence/p/", self.results)
        data = bundle.make_archive(files, self.results, manifest)
        zip_path = self.tmp / "e.zip"
        zip_path.write_bytes(data)
        ok, missing, wrong, extra = bundle.verify(zip_path)
        self.assertIn("all/telemetry.json", ok)
        self.assertEqual((missing, wrong, extra), ([], [], []))

    # --- reading it back ---

    def evidence_zip(self, with_telemetry):
        files = {"all/output.xml": OUTPUT_XML.encode("utf-8"),
                 "manifest.json": json.dumps(dict(INFO, xray_test_execution="SCRUM-130")).encode("utf-8")}
        if with_telemetry:
            files["all/telemetry.json"] = json.dumps(self.doc).encode("utf-8")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return buffer.getvalue()

    def test_read_a_zip_with_telemetry(self):
        doc = read.from_zip(self.evidence_zip(True))
        self.assertEqual(doc["origin"], read.FROM_FILE)
        self.assertEqual(doc["tests"], self.doc["tests"])

    def test_an_older_zip_is_rebuilt_from_its_output_xml_and_manifest(self):
        doc = read.from_zip(self.evidence_zip(False))
        self.assertEqual(doc["origin"], read.REBUILT)
        self.assertEqual((doc["build"]["job"], doc["build"]["xray_test_execution"]), ("lab-all", "SCRUM-130"))
        self.assertEqual(doc["tests"], self.doc["tests"])

    def test_a_folder_of_zips_and_loose_files_becomes_tables(self):
        folder = self.tmp / "downloads"
        (folder / "loose" / "all").mkdir(parents=True)
        (folder / "a.zip").write_bytes(self.evidence_zip(True))
        (folder / "loose" / "all" / "output.xml").write_text(OUTPUT_XML, encoding="utf-8")
        (folder / "loose" / "manifest.json").write_text(json.dumps(dict(INFO, build="7")), encoding="utf-8")
        (folder / "broken.zip").write_bytes(b"not a zip")
        data = read.from_folder(folder)
        self.assertEqual(sorted(data.builds["build"]), ["20", "7"])
        self.assertEqual(sorted(data.builds["origin"]), [read.REBUILT, read.FROM_FILE])
        self.assertEqual(len(data.tests), 8)
        self.assertEqual(set(data.waits["job"]), {"lab-all"})
        self.assertEqual([Path(where).name for where, _ in data.skipped], ["broken.zip"])

    def test_read_every_build_in_s3_zipped_or_older(self):
        s3 = boto3.client("s3", region_name="eu-west-2", aws_access_key_id="t", aws_secret_access_key="t")
        stub = Stubber(s3)
        new = "evidence/lab-all/2026/12/26/20-abcdef1/"
        old = "evidence/lab-all/2026/12/24/9-1234567/"
        stub.add_response("list_objects_v2", {"Contents": [
            {"Key": new + "evidence-lab-all-20-abcdef1.zip"},
            {"Key": old + "all/output.xml"}, {"Key": old + "all/log.html"}, {"Key": old + "manifest.json"}]},
            {"Bucket": "bkt", "Prefix": "evidence/lab-all/"})

        def body(data):
            return {"Body": StreamingBody(io.BytesIO(data), len(data))}

        # oldest build first: its files from before the zip, then the zipped one
        stub.add_response("get_object", body(json.dumps(dict(INFO, build="9")).encode("utf-8")),
                          {"Bucket": "bkt", "Key": old + "manifest.json"})
        stub.add_response("get_object", body(OUTPUT_XML.encode("utf-8")),
                          {"Bucket": "bkt", "Key": old + "all/output.xml"})
        stub.add_response("get_object", body(self.evidence_zip(True)),
                          {"Bucket": "bkt", "Key": new + "evidence-lab-all-20-abcdef1.zip"})
        with stub:
            data = read.from_s3(s3, "bkt", "evidence/lab-all/")
            stub.assert_no_pending_responses()
        self.assertEqual(sorted(data.builds["build"]), ["20", "9"])
        self.assertEqual(data.skipped, [])

    # --- the command line ---

    def test_build_command_reports_and_fails_without_results(self):
        with mock.patch.object(bundle, "RESULTS", self.results), \
                mock.patch.object(bundle, "build_info", return_value=INFO), mock.patch("sys.stdout"):
            self.assertEqual(main(["build", "--suite", "all"]), 0)
        self.assertTrue((self.results / "all" / "telemetry.json").exists())
        with mock.patch.object(bundle, "RESULTS", self.results), mock.patch("sys.stderr") as err:
            self.assertEqual(main(["build", "--suite", "grpc"]), 1)
        self.assertIn("Telemetry not written", "".join(c.args[0] for c in err.write.call_args_list))

    def test_summary_of_a_zip_shows_the_waits(self):
        zip_path = self.tmp / "e.zip"
        zip_path.write_bytes(self.evidence_zip(True))
        with mock.patch("sys.stdout") as out:
            self.assertEqual(main(["summary", str(zip_path)]), 0)
        printed = "".join(c.args[0] for c in out.write.call_args_list)
        self.assertIn("lab-all #20 abcdef1: 2 passed, 1 failed, 1 skipped", printed)
        self.assertIn("Wait For Kafka Messages In Elasticsearch", printed)
        self.assertIn("1 timed out", printed)


class SchemaTwoTest(unittest.TestCase):
    """Stage 3: the fault and mutant switches, the PC's state, and older (version 1) documents."""

    def doc(self, **kwargs):
        return build.from_output_xml(OUTPUT_XML.encode("utf-8"), "all/output.xml", INFO, "SCRUM-130", 4, **kwargs)

    def test_a_version_1_document_is_still_read(self):
        doc = self.doc()
        for name in ("fault_injection", "mutant", "host"):
            doc["build"].pop(name)
        doc["schema_version"] = 1
        self.assertEqual(problems(doc), [])

    def test_version_2_needs_its_fields(self):
        doc = self.doc()
        doc["build"].pop("host")
        self.assertIn("build: host is missing", problems(doc))

    def test_switches_and_host_are_recorded(self):
        from telemetry import host
        sample = host.sample()
        doc = self.doc(fault_injection="consumer-slow:1000", mutant=None, host=sample)
        self.assertEqual(problems(doc), [])
        self.assertEqual(doc["build"]["fault_injection"], "consumer-slow:1000")
        self.assertGreater(sample["total_memory_mb"] or 1, 0)

    def test_a_switch_set_to_none_is_off(self):
        for value, expected in (("", None), ("none", None), ("None", None), (" es-pause:30 ", "es-pause:30")):
            with self.subTest(value), mock.patch.dict(os.environ, {"LAB_FAULT": value}):
                self.assertEqual(build.switched_on("LAB_FAULT"), expected)

    def test_the_merged_run_takes_the_earliest_suite_sample(self):
        from telemetry import host
        with tempfile.TemporaryDirectory() as folder:
            results = Path(folder)
            for suite, at, free in (("grpc", "2026-12-26T10:02:00Z", 5000), ("kafka", "2026-12-26T10:00:00Z", 400)):
                (results / suite).mkdir()
                (results / suite / host.FILE_NAME).write_text(json.dumps({
                    "sampled": at, "cpu_count": 8, "free_memory_mb": free, "total_memory_mb": 16000,
                    "memory_load_pct": 97}), encoding="utf-8")
            (results / "es").mkdir()
            (results / "es" / host.FILE_NAME).write_text("not json", encoding="utf-8")
            self.assertEqual(host.pick(results, "all")["free_memory_mb"], 400)
            self.assertEqual(host.pick(results, "grpc")["free_memory_mb"], 5000)
            self.assertIsNone(host.pick(results, "e2e"))


if __name__ == "__main__":
    unittest.main()
