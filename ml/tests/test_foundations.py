"""
Tests for stage 3 phase 3a: the dataset and its S3 snapshots, baselines, features, build health (statistics),
flaky tests, coverage and traceability, insights. S3 is replaced by botocore's Stubber: nothing is sent anywhere.

    .venv\\Scripts\\python.exe -m unittest discover -s ml\\tests -t .
"""

import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

import boto3
from botocore.response import StreamingBody
from botocore.stub import ANY, Stubber

from ml import baselines, dataset, features, flaky, gaps, health, insights, registry, store
from ml.__main__ import main
from ml.tests.helpers import doc, metrics
from telemetry.contract import problems

BUCKET = "test-bucket"


def history(n, start=1, **kwargs):
    return [doc(b, jitter=0.5, **kwargs) for b in range(start, start + n)]


def zipped(telemetry):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("all/telemetry.json", json.dumps(telemetry))
        z.writestr("manifest.json", "{}")
    return buffer.getvalue()


def body(data):
    return StreamingBody(io.BytesIO(data), len(data))


class HelperTest(unittest.TestCase):
    def test_synthetic_builds_meet_the_telemetry_contract(self):
        self.assertEqual(problems(doc(1, metrics=metrics(), host={
            "sampled": "2026-12-26T10:00:00Z", "cpu_count": 8, "free_memory_mb": 6000, "total_memory_mb": 16000,
            "memory_load_pct": 60})), [])


class DatasetTest(unittest.TestCase):
    def test_a_folder_of_telemetry_gives_a_dataset_in_build_order(self):
        with tempfile.TemporaryDirectory() as folder:
            for b in (3, 1, 2):
                (Path(folder) / str(b)).mkdir()
                (Path(folder) / str(b) / "telemetry.json").write_text(json.dumps(doc(b)), encoding="utf-8")
            data, skipped = dataset.from_folder(folder)
        self.assertEqual(skipped, [])
        self.assertEqual([d["build"]["build"] for d in data.docs], ["1", "2", "3"])
        self.assertEqual(data.job, "lab-all")

    def test_the_snapshot_name_is_its_content(self):
        records = [dataset.record(doc(b), f"k{b}", None) for b in (1, 2)]
        a, _ = dataset.Dataset("lab-all").extended(records)
        b, _ = dataset.Dataset("lab-all").extended(list(reversed(records)))
        self.assertEqual(a.hash, b.hash)  # build order, not arrival order
        c, added = a.extended([dataset.record(doc(2), "k2-again", None), dataset.record(doc(3), "k3", None)])
        self.assertEqual(added, 1)        # build 2 is not added twice
        self.assertEqual(c.parent, a.hash)
        self.assertNotEqual(c.hash, a.hash)
        self.assertEqual(dataset.Dataset.from_json(json.loads(json.dumps(c.to_json()))).hash, c.hash)

    def test_s3_reads_only_new_builds_and_writes_a_new_snapshot(self):
        s3 = boto3.client("s3", region_name="eu-west-2", aws_access_key_id="x", aws_secret_access_key="y")
        old = dataset.Dataset("lab-all", [dataset.record(doc(20), "evidence/lab-all/2026/12/26/20-aaaaaaa/e20.zip",
                                                         "a" * 64)])
        old_key = dataset.snapshot_key("lab-all", old.hash)
        z21 = zipped(doc(21))
        with Stubber(s3) as stub:
            stub.add_response("get_object", {"Body": body(store.canonical({"key": old_key, "hash": old.hash}))},
                              {"Bucket": BUCKET, "Key": "ml/datasets/lab-all/latest.json"})
            stub.add_response("get_object", {"Body": body(store.canonical(old.to_json()))},
                              {"Bucket": BUCKET, "Key": old_key})
            stub.add_response("list_objects_v2", {"Contents": [
                {"Key": "evidence/lab-all/2026/12/26/20-aaaaaaa/e20.zip"},
                {"Key": "evidence/lab-all/2026/12/26/21-bbbbbbb/e21.zip"}], "IsTruncated": False},
                {"Bucket": BUCKET, "Prefix": "evidence/lab-all/"})
            stub.add_response("get_object", {"Body": body(z21)},
                              {"Bucket": BUCKET, "Key": "evidence/lab-all/2026/12/26/21-bbbbbbb/e21.zip"})
            stub.add_response("put_object", {}, {"Bucket": BUCKET, "Key": ANY, "Body": ANY,
                                                 "ContentType": "application/json", "ChecksumSHA256": ANY})
            stub.add_response("put_object", {}, {"Bucket": BUCKET, "Key": "ml/datasets/lab-all/latest.json",
                                                 "Body": ANY, "ContentType": "application/json",
                                                 "ChecksumSHA256": ANY})
            data, added, skipped = dataset.update_from_s3(s3, BUCKET, "lab-all")
            stub.assert_no_pending_responses()
        self.assertEqual((added, skipped), (1, []))
        self.assertEqual([d["build"]["build"] for d in data.docs], ["20", "21"])
        self.assertEqual(data.parent, old.hash)
        self.assertEqual(data.records[-1]["zip_sha256"], store.sha256(z21))

    def test_a_snapshot_changed_after_it_was_written_is_refused(self):
        s3 = boto3.client("s3", region_name="eu-west-2", aws_access_key_id="x", aws_secret_access_key="y")
        data = dataset.Dataset("lab-all", [dataset.record(doc(1), "k1", None)])
        written = data.hash
        tampered = json.loads(json.dumps(data.to_json()))
        tampered["records"][0]["telemetry"]["build"]["elapsed_s"] = 1.0
        with Stubber(s3) as stub:
            stub.add_response("get_object", {"Body": body(store.canonical({"key": "ml/datasets/lab-all/x.json",
                                                                           "hash": written}))})
            stub.add_response("get_object", {"Body": body(store.canonical(tampered))})
            with self.assertRaisesRegex(store.StoreError, "does not match its hash"):
                dataset.load_latest(s3, BUCKET, "lab-all")

    def test_ml_never_writes_outside_its_area(self):
        with self.assertRaisesRegex(store.StoreError, "only below ml/"):
            store.put_json(None, BUCKET, "evidence/lab-all/x.json", {})


class BaselinesTest(unittest.TestCase):
    def test_segments_and_labels(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "b.csv"
            path.write_text("job,from_build,reason\nlab-all,18,x\nlab-all,30,y\nlab-es,5,z\n", encoding="utf-8")
            self.assertEqual([baselines.segment("lab-all", b, path) for b in (3, 18, 29, 31)], [0, 18, 18, 30])
            self.assertEqual(baselines.segment("lab-grpc", 9, path), 0)
        self.assertIn(("lab-all", "21"), baselines.labels())
        self.assertEqual(len(baselines.removed_as_redundant()), 8)


class FeaturesTest(unittest.TestCase):
    def test_comparable_builds_share_job_setting_segment_and_are_normal(self):
        docs = [doc(18), doc(19, parallel=1), doc(20, fault="consumer-slow:1000"), doc(21), doc(22, mutant="m01"),
                doc(17), doc(23, job="lab-es"), doc(24), doc(30)]
        target = doc(25)
        found = [d["build"]["build"] for d in features.comparable(docs, target, {("lab-all", "21"): {}})]
        self.assertEqual(found, ["18", "24"])  # 17: before the reset; 21: labelled; 30: later

    def test_build_features(self):
        f = features.build_features(doc(1, metrics=metrics(letters={"unsigned": 1, "expired": 2}), polls=3, host={
            "sampled": "x", "cpu_count": 8, "free_memory_mb": 500, "total_memory_mb": 16000, "memory_load_pct": 97}))
        self.assertEqual(f["retries"], 2)
        self.assertEqual(f["dead_letters"], 3)
        self.assertEqual(f["not_indexed"], 4)
        self.assertEqual(f["grpc_error_share"], 0.1)
        self.assertEqual(f["free_memory_mb"], 500)
        self.assertEqual(features.kind("end_to_end_p95_s"), "latency")
        self.assertEqual(features.label("suite_s:Kafka pipeline"), "Kafka pipeline suite")


class HealthTest(unittest.TestCase):
    def test_too_few_builds_is_collecting(self):
        result = health.assess(doc(9), history(4))
        self.assertEqual(result["status"], "collecting")
        self.assertIn("4 of 5", result["text"])

    def test_a_normal_build_is_normal(self):
        result = health.assess(doc(9, jitter=0.5), history(8))
        self.assertEqual(result["status"], "normal", result["flags"] + result["tests"])

    def test_a_slow_build_is_unusual_with_reasons(self):
        past = history(8, metrics=metrics())
        result = health.assess(doc(9, scale=4, metrics=metrics(e2e=7.8, bulk=5.9, lag=6)), past)
        self.assertEqual(result["status"], "unusual")
        flagged = {f["feature"] for f in result["flags"]}
        self.assertTrue({"end_to_end_p95_s", "bulk_p95_s", "wait_max_s:Wait For Kafka Messages In Elasticsearch"}
                        <= flagged, flagged)
        self.assertIn("SCRUM-59 TC004", " ".join(f["text"] for f in result["tests"]))
        self.assertEqual(len(result["reasons"]), 3)
        self.assertRegex(result["reasons"][0], r"\dx its median")

    def test_a_small_change_is_not_flagged_even_when_far_from_usual(self):
        # identical history: a tiny spread makes 1.2x a large z-score, but it is not a real difference
        result = health.assess(doc(9, scale=1.2), [doc(b) for b in range(1, 9)])
        self.assertEqual(result["status"], "normal", result["flags"] + result["tests"])

    def test_low_free_memory_is_flagged_downwards(self):
        host = {"sampled": "x", "cpu_count": 8, "total_memory_mb": 16000, "memory_load_pct": 50}
        past = [doc(b, jitter=0.5, host={**host, "free_memory_mb": 6000 + 50 * b}) for b in range(1, 9)]
        result = health.assess(doc(9, jitter=0.5, host={**host, "free_memory_mb": 400}), past)
        self.assertEqual([f["feature"] for f in result["flags"]], ["free_memory_mb"])
        self.assertIn("free memory at the start 400 MB", result["flags"][0]["text"])


class FlakyTest(unittest.TestCase):
    def test_the_credible_interval(self):
        rate, low, high = flaky.interval(0, 30)
        self.assertLess(rate, 0.02)
        self.assertEqual(low, flaky.interval(0, 30)[1])
        self.assertLess(high, 0.07)
        rate, low, high = flaky.interval(3, 30)
        self.assertTrue(low < 0.1 < high)

    def test_verdicts(self):
        docs = [doc(b, commit="same" if b in (4, 5) else None,
                    statuses={"SCRUM-56": "FAIL" if b == 4 else "PASS",       # flaky: same commit
                              "SCRUM-59": "FAIL" if b >= 8 else "PASS",       # broken since 8
                              "SCRUM-20": "FAIL" if b == 2 else "PASS"})      # failed once
                for b in range(1, 11)]
        verdicts = {t["test"]: t for t in flaky.assess(docs)["tests"]}
        self.assertEqual(verdicts["SCRUM-59"]["verdict"], "broken")
        self.assertEqual(verdicts["SCRUM-59"]["since_build"], 8)
        self.assertEqual(verdicts["SCRUM-56"]["verdict"], "flaky")
        self.assertEqual(verdicts["SCRUM-20"]["verdict"], "failed once")
        self.assertEqual(list(verdicts)[0], "SCRUM-59")  # most worrying first

    def test_removed_tests_are_left_out(self):
        docs = [doc(b, statuses={"SCRUM-20": "FAIL" if b == 2 else "PASS"}) for b in range(1, 5)]
        self.assertEqual(flaky.assess(docs, current={"SCRUM-56", "SCRUM-59"})["tests"], [])

    def test_many_polls_is_near_flaky(self):
        found = flaky.assess([doc(b, polls=4) for b in range(1, 6)])["tests"]
        self.assertEqual([(t["test"], t["verdict"]) for t in found], [("SCRUM-59", "near-flaky")])


class GapsTest(unittest.TestCase):
    def test_parsers(self):
        self.assertEqual(gaps.rpcs("service S {\n  rpc A (X) returns (Y);\n  rpc B(X) returns (stream Y);\n}"),
                         ["A", "B"])
        self.assertEqual(gaps.dead_letter_reasons(gaps.VERIFIER.read_text(encoding="utf-8")),
                         ["unsigned", "unknown-key", "expired", "bad-signature"])
        self.assertIn("metrics", gaps.acl_principals(gaps.COMPOSE.read_text(encoding="utf-8")))

    def test_assess_the_repository(self):
        by_method = {"GetEmployee": {"OK": 10, "NOT_FOUND": 2}, "CreateEmployee": {"OK": 3}}
        docs = [doc(1, metrics=metrics(by_method=by_method, letters={"unsigned": 1, "expired": 1}))]
        result = gaps.assess(docs, {"SCRUM-20": "Get Employee", "SCRUM-27": "Search Multiple Departments"})
        self.assertIn("StreamEmployees", result["grpc"]["never_called"])
        self.assertIn("INVALID_ARGUMENT", result["grpc"]["codes_never_seen"])
        self.assertEqual(result["dead_letters"]["never_produced"], ["unknown-key", "bad-signature"])
        self.assertGreaterEqual(result["traceability"]["robot_tests"], 50)
        self.assertEqual(result["traceability"]["xray_without_robot"], ["SCRUM-27"])
        self.assertNotIn("SCRUM-20", result["traceability"]["robot_keys_not_in_xray"])

    def test_no_service_figures_says_so(self):
        result = gaps.assess([doc(1)])
        self.assertIn("no per-method figures yet", result["grpc"]["text"][0])
        self.assertIn("no service figures yet", result["dead_letters"]["text"][0])


class InsightsTest(unittest.TestCase):
    def data(self, docs):
        return dataset.Dataset("lab-all").extended([dataset.record(d, f"k{d['build']['build']}", None)
                                                    for d in docs])[0]

    def test_insights_for_the_latest_build(self):
        data = self.data(history(8, metrics=metrics()) + [doc(9, scale=4, metrics=metrics(e2e=7.8, bulk=5.9))])
        insight = insights.for_build(data)
        self.assertEqual(insight["build"], "9")
        self.assertTrue(insight["advisory"])
        self.assertEqual(insight["health"]["status"], "unusual")
        self.assertTrue(insights.headline(insight).startswith("ML: unusual: "))
        self.assertEqual(insight["lineage"]["dataset"]["snapshot"], data.hash)
        self.assertEqual(insight["lineage"]["evidence"]["source"], "k9")
        text = "\n".join(insights.lines(insight))
        self.assertIn("lineage: dataset", text)
        json.dumps(insight)  # it can be stored

    def test_a_switched_on_build_is_named_and_never_a_baseline(self):
        data = self.data(history(8) + [doc(9, fault="es-pause:30", scale=3)])
        insight = insights.for_build(data)
        self.assertEqual(insight["switched_on"]["fault_injection"], "es-pause:30")
        self.assertIn("switched on: fault_injection es-pause:30", "\n".join(insights.lines(insight)))


class RegistryTest(unittest.TestCase):
    def test_a_model_file_is_loaded_only_with_its_hash(self):
        self.assertEqual(registry.verified(b"model", store.sha256(b"model")), b"model")
        with self.assertRaisesRegex(store.StoreError, "not loaded"):
            registry.verified(b"changed", store.sha256(b"model"))

    def test_card(self):
        data = dataset.Dataset("lab-all", [dataset.record(doc(1), "k1", None)])
        c = registry.card(health.MODEL, "UC1", data, 1, ["total_s"])
        self.assertEqual((c["name"], c["data"]["snapshot"], c["settings"]["min_builds"]),
                         ("build-health-statistics", data.hash, 5))


class CommandTest(unittest.TestCase):
    def test_status_and_insights_from_a_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            for d in history(7):
                sub = Path(folder) / d["build"]["build"]
                sub.mkdir()
                (sub / "telemetry.json").write_text(json.dumps(d), encoding="utf-8")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["status", "--history", folder]), 0)
                self.assertEqual(main(["insights", "--history", folder, "--json", str(Path(folder) / "i.json")]), 0)
            self.assertIn("UC1 statistics for the latest group: on", out.getvalue())
            self.assertIn("ML: normal, compared with 6 builds", out.getvalue())
            self.assertEqual(json.loads((Path(folder) / "i.json").read_text(encoding="utf-8"))["build"], "7")
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(main(["headline", str(Path(folder) / "i.json")]), 0)
            self.assertEqual(out.getvalue().strip(), "ML: normal, compared with 6 builds")

    def test_a_local_run_is_judged_as_the_next_build(self):
        from ml import __main__ as cli
        data = InsightsTest().data(history(7))
        local = doc(0, job="local")
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "all").mkdir()
            (Path(folder) / "all" / "telemetry.json").write_text(json.dumps(local), encoding="utf-8")
            from evidence import bundle
            old, bundle.RESULTS = bundle.RESULTS, Path(folder)
            try:
                target = cli._target("all", data)
            finally:
                bundle.RESULTS = old
        self.assertEqual((target["build"]["job"], target["build"]["build"], target["build"]["origin_job"]),
                         ("lab-all", "8", "local"))
        insight = insights.for_build(data, target)
        self.assertEqual(insight["judged_as"], {"job": "local", "build": "0"})
        self.assertEqual(insight["health"]["comparable_builds"], 7)
        self.assertIn("a local run", insights.lines(insight)[0])

    def test_a_chaos_build_is_judged_against_lab_all(self):
        from ml import __main__ as cli
        from evidence import bundle
        data = InsightsTest().data(history(7))
        chaos_build = doc(3, job="lab-chaos", fault="es-pause:30", scale=3)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "all").mkdir()
            (Path(folder) / "all" / "telemetry.json").write_text(json.dumps(chaos_build), encoding="utf-8")
            old, bundle.RESULTS = bundle.RESULTS, Path(folder)
            try:
                target = cli._target("all", data)
            finally:
                bundle.RESULTS = old
        insight = insights.for_build(data, target)
        self.assertEqual(insight["judged_as"], {"job": "lab-chaos", "build": "3"})
        self.assertEqual(insight["health"]["comparable_builds"], 7)
        self.assertIn("lab-chaos #3", insights.lines(insight)[0])
        self.assertIn("judged against lab-all's builds", insights.lines(insight)[0])

    def test_save_needs_s3(self):
        with tempfile.TemporaryDirectory() as folder:
            sub = Path(folder) / "1"
            sub.mkdir()
            (sub / "telemetry.json").write_text(json.dumps(doc(1)), encoding="utf-8")
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                self.assertEqual(main(["insights", "--history", folder, "--save"]), 1)
            self.assertIn("only with --history s3", err.getvalue())


if __name__ == "__main__":
    unittest.main()
