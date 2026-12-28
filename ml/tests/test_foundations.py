"""
Tests for stage 3 phase 3a: the dataset and its S3 snapshots, baselines, features, build health (statistics),
flaky tests, coverage and traceability, insights. S3 is replaced by botocore's Stubber: nothing is sent anywhere.

    .venv\\Scripts\\python.exe -m pytest ml\\tests\\test_foundations.py
"""

import io
import json
import zipfile
import re
import pytest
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

def create_data(docs):
    return dataset.Dataset("lab-all").extended([dataset.record(d, f"k{d['build']['build']}", None)
                                                for d in docs])[0]


def test_synthetic_builds_meet_the_telemetry_contract():
    assert problems(doc(1, metrics=metrics(), host={
        "sampled": "2026-12-26T10:00:00Z", "cpu_count": 8, "free_memory_mb": 6000, "total_memory_mb": 16000,
        "memory_load_pct": 60})) == []


def test_a_folder_of_telemetry_gives_a_dataset_in_build_order(tmp_path):
    for b in (3, 1, 2):
        (tmp_path / str(b)).mkdir()
        (tmp_path / str(b) / "telemetry.json").write_text(json.dumps(doc(b)), encoding="utf-8")
    data, skipped = dataset.from_folder(tmp_path)
    assert skipped == []
    assert [d["build"]["build"] for d in data.docs] == ["1", "2", "3"]
    assert data.job == "lab-all"


def test_the_snapshot_name_is_its_content():
    records = [dataset.record(doc(b), f"k{b}", None) for b in (1, 2)]
    a, _ = dataset.Dataset("lab-all").extended(records)
    b, _ = dataset.Dataset("lab-all").extended(list(reversed(records)))
    assert a.hash == b.hash  # build order, not arrival order
    c, added = a.extended([dataset.record(doc(2), "k2-again", None), dataset.record(doc(3), "k3", None)])
    assert added == 1        # build 2 is not added twice
    assert c.parent == a.hash
    assert c.hash != a.hash
    assert dataset.Dataset.from_json(json.loads(json.dumps(c.to_json()))).hash == c.hash

def test_s3_reads_only_new_builds_and_writes_a_new_snapshot():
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
    assert (added, skipped) == (1, [])
    assert [d["build"]["build"] for d in data.docs] == ["20", "21"]
    assert data.parent == old.hash
    assert data.records[-1]["zip_sha256"] == store.sha256(z21)

def test_a_snapshot_changed_after_it_was_written_is_refused():
    s3 = boto3.client("s3", region_name="eu-west-2", aws_access_key_id="x", aws_secret_access_key="y")
    data = dataset.Dataset("lab-all", [dataset.record(doc(1), "k1", None)])
    written = data.hash
    tampered = json.loads(json.dumps(data.to_json()))
    tampered["records"][0]["telemetry"]["build"]["elapsed_s"] = 1.0
    with Stubber(s3) as stub:
        stub.add_response("get_object", {"Body": body(store.canonical({"key": "ml/datasets/lab-all/x.json",
                                                                       "hash": written}))})
        stub.add_response("get_object", {"Body": body(store.canonical(tampered))})
        with pytest.raises(store.StoreError, match="does not match its hash"):
            dataset.load_latest(s3, BUCKET, "lab-all")

def test_ml_never_writes_outside_its_area():
    with pytest.raises(store.StoreError, match="only below ml/"):
        store.put_json(None, BUCKET, "evidence/lab-all/x.json", {})


def test_segments_and_labels(tmp_path):

    path = tmp_path / "b.csv"
    path.write_text("job,from_build,reason\nlab-all,18,x\nlab-all,30,y\nlab-es,5,z\n", encoding="utf-8")
    assert [baselines.segment("lab-all", b, path) for b in (3, 18, 29, 31)] == [0, 18, 18, 30]
    assert baselines.segment("lab-grpc", 9, path) == 0
    assert "lab-all", "21" in baselines.labels()
    assert len(baselines.removed_as_redundant()) == 8


def test_comparable_builds_share_job_setting_segment_and_are_normal():
    docs = [doc(18), doc(19, parallel=1), doc(20, fault="consumer-slow:1000"), doc(21), doc(22, mutant="m01"),
            doc(17), doc(23, job="lab-es"), doc(24), doc(30)]
    target = doc(25)
    found = [d["build"]["build"] for d in features.comparable(docs, target, {("lab-all", "21"): {}})]
    assert found == ["18", "24"]  # 17: before the reset; 21: labelled; 30: later

def test_build_features():
    f = features.build_features(doc(1, metrics=metrics(letters={"unsigned": 1, "expired": 2}), polls=3, host={
        "sampled": "x", "cpu_count": 8, "free_memory_mb": 500, "total_memory_mb": 16000, "memory_load_pct": 97}))
    assert f["retries"] == 2
    assert f["dead_letters"] == 3
    assert f["not_indexed"] == 4
    assert f["grpc_error_share"] == 0.1
    assert f["free_memory_mb"] == 500
    assert features.kind("end_to_end_p95_s") == "latency"
    assert features.label("suite_s:Kafka pipeline") == "Kafka pipeline suite"


def test_too_few_builds_is_collecting():
    result = health.assess(doc(9), history(4))
    assert result["status"] == "collecting"
    assert "4 of 5" in result["text"]

def test_a_normal_build_is_normal():
    result = health.assess(doc(9, jitter=0.5), history(8))
    assert result["status"] == "normal", result["flags"] + result["tests"]

def test_a_slow_build_is_unusual_with_reasons():
    past = history(8, metrics=metrics())
    result = health.assess(doc(9, scale=4, metrics=metrics(e2e=7.8, bulk=5.9, lag=6)), past)
    assert result["status"] == "unusual"
    flagged = {f["feature"] for f in result["flags"]}
    assert ({"end_to_end_p95_s", "bulk_p95_s", "wait_max_s:Wait For Kafka Messages In Elasticsearch"} <= flagged, flagged)
    assert "SCRUM-59 TC004" in " ".join(f["text"] for f in result["tests"])
    assert len(result["reasons"]) == 3
    assert re.search(r"\dx its median", result["reasons"][0])

def test_a_small_change_is_not_flagged_even_when_far_from_usual():
    # identical history: a tiny spread makes 1.2x a large z-score, but it is not a real difference
    result = health.assess(doc(9, scale=1.2), [doc(b) for b in range(1, 9)])
    assert result["status"] == "normal", result["flags"] + result["tests"]

def test_low_free_memory_is_flagged_downwards():
    host = {"sampled": "x", "cpu_count": 8, "total_memory_mb": 16000, "memory_load_pct": 50}
    past = [doc(b, jitter=0.5, host={**host, "free_memory_mb": 6000 + 50 * b}) for b in range(1, 9)]
    result = health.assess(doc(9, jitter=0.5, host={**host, "free_memory_mb": 400}), past)
    assert [f["feature"] for f in result["flags"]] == ["free_memory_mb"]
    assert "free memory at the start 400 MB" in result["flags"][0]["text"]


def test_the_credible_interval():
    rate, low, high = flaky.interval(0, 30)
    assert rate < 0.02
    assert low == flaky.interval(0, 30)[1]
    assert high < 0.07
    rate, low, high = flaky.interval(3, 30)
    assert low < 0.1 < high

def test_verdicts():
    docs = [doc(b, commit="same" if b in (4, 5) else None,
                statuses={"SCRUM-56": "FAIL" if b == 4 else "PASS",       # flaky: same commit
                          "SCRUM-59": "FAIL" if b >= 8 else "PASS",       # broken since 8
                          "SCRUM-20": "FAIL" if b == 2 else "PASS"})      # failed once
            for b in range(1, 11)]
    verdicts = {t["test"]: t for t in flaky.assess(docs)["tests"]}
    assert verdicts["SCRUM-59"]["verdict"] == "broken"
    assert verdicts["SCRUM-59"]["since_build"] == 8
    assert verdicts["SCRUM-56"]["verdict"] == "flaky"
    assert verdicts["SCRUM-20"]["verdict"] == "failed once"
    assert list(verdicts)[0] == "SCRUM-59"  # most worrying first

def test_removed_tests_are_left_out():
    docs = [doc(b, statuses={"SCRUM-20": "FAIL" if b == 2 else "PASS"}) for b in range(1, 5)]
    assert flaky.assess(docs, current={"SCRUM-56", "SCRUM-59"})["tests"] == []

def test_many_polls_is_near_flaky():
    found = flaky.assess([doc(b, polls=4) for b in range(1, 6)])["tests"]
    assert [(t["test"], t["verdict"]) for t in found] == [("SCRUM-59", "near-flaky")]


def test_parsers():
    assert gaps.rpcs("service S {\n  rpc A (X) returns (Y);\n  rpc B(X) returns (stream Y);\n}") ==["A", "B"]
    assert gaps.dead_letter_reasons(gaps.VERIFIER.read_text(encoding="utf-8")) == ["unsigned", "unknown-key", "expired", "bad-signature"]
    assert "metrics" in gaps.acl_principals(gaps.COMPOSE.read_text(encoding="utf-8"))

def test_assess_the_repository():
    by_method = {"GetEmployee": {"OK": 10, "NOT_FOUND": 2}, "CreateEmployee": {"OK": 3}}
    docs = [doc(1, metrics=metrics(by_method=by_method, letters={"unsigned": 1, "expired": 1}))]
    result = gaps.assess(docs, {"SCRUM-20": "Get Employee", "SCRUM-27": "Search Multiple Departments"})
    assert "StreamEmployees" in result["grpc"]["never_called"]
    assert "INVALID_ARGUMENT" in result["grpc"]["codes_never_seen"]
    assert result["dead_letters"]["never_produced"] == ["unknown-key", "bad-signature"]
    assert result["traceability"]["robot_tests"] >= 50
    assert result["traceability"]["xray_without_robot"] == ["SCRUM-27"]
    assert "SCRUM-20" not in result["traceability"]["robot_keys_not_in_xray"]

def test_no_service_figures_says_so():
    result = gaps.assess([doc(1)])
    assert "no per-method figures yet" in result["grpc"]["text"][0]
    assert "no service figures yet" in result["dead_letters"]["text"][0]


def test_insights_for_the_latest_build():
    data = create_data(history(8, metrics=metrics()) + [doc(9, scale=4, metrics=metrics(e2e=7.8, bulk=5.9))])
    insight = insights.for_build(data)
    assert insight["build"] == "9"
    assert insight["advisory"]
    assert insight["health"]["status"] == "unusual"
    assert insights.headline(insight).startswith("ML: unusual: ")
    assert insight["lineage"]["dataset"]["snapshot"] == data.hash
    assert insight["lineage"]["evidence"]["source"] == "k9"
    text = "\n".join(insights.lines(insight))
    assert "lineage: dataset" in text
    json.dumps(insight)  # it can be stored

def test_a_switched_on_build_is_named_and_never_a_baseline():
    data = create_data(history(8) + [doc(9, fault="es-pause:30", scale=3)])
    insight = insights.for_build(data)
    assert insight["switched_on"]["fault_injection"] == "es-pause:30"
    assert "switched on: fault_injection es-pause:30" in "\n".join(insights.lines(insight))


def test_a_model_file_is_loaded_only_with_its_hash():
    assert registry.verified(b"model", store.sha256(b"model")) == b"model"
    with pytest.raises(store.StoreError, match="not loaded"):
        registry.verified(b"changed", store.sha256(b"model"))

def test_card():
    data = dataset.Dataset("lab-all", [dataset.record(doc(1), "k1", None)])
    c = registry.card(health.MODEL, "UC1", data, 1, ["total_s"])
    assert (c["name"], c["data"]["snapshot"], c["settings"]["min_builds"]) == ("build-health-statistics", data.hash, 5)


def test_status_and_insights_from_a_folder(tmp_path, capsys):
    for d in history(7):
        sub = tmp_path / d["build"]["build"]
        sub.mkdir()
        (sub / "telemetry.json").write_text(json.dumps(d), encoding="utf-8")
    assert main(["status", "--history", str(tmp_path)]) == 0
    assert main(["insights", "--history", str(tmp_path), "--json", str(tmp_path / "i.json")]) == 0
    out = capsys.readouterr().out
    assert "UC1 statistics for the latest group: on" in out
    assert "ML: normal, compared with 6 builds" in out
    assert json.loads((tmp_path / "i.json").read_text(encoding="utf-8"))["build"] == "7"
    assert main(["headline", str(tmp_path / "i.json")]) == 0
    assert capsys.readouterr().out.strip() == "ML: normal, compared with 6 builds"


def test_a_local_run_is_judged_as_the_next_build(tmp_path, monkeypatch):
    from ml import __main__ as cli
    from evidence import bundle
    data = create_data(history(7))
    local = doc(0, job="local")
    (tmp_path / "all").mkdir()
    (tmp_path / "all" / "telemetry.json").write_text(json.dumps(local), encoding="utf-8")
    monkeypatch.setattr(bundle, "RESULTS", tmp_path)
    target = cli._target("all", data)
    expected = ("lab-all", "8", "local")
    assert (target["build"]["job"], target["build"]["build"], target["build"]["origin_job"]) == expected
    insight = insights.for_build(data, target)
    assert insight["judged_as"] == {"job": "local", "build": "0"}
    assert insight["health"]["comparable_builds"] == 7
    assert "a local run" in insights.lines(insight)[0]


def test_a_chaos_build_is_judged_against_lab_all(tmp_path, monkeypatch):
    from ml import __main__ as cli
    from evidence import bundle
    data = create_data(history(7))
    chaos_build = doc(3, job="lab-chaos", fault="es-pause:30", scale=3)
    (tmp_path / "all").mkdir()
    (tmp_path / "all" / "telemetry.json").write_text(json.dumps(chaos_build), encoding="utf-8")
    monkeypatch.setattr(bundle, "RESULTS", tmp_path)
    target = cli._target("all", data)
    insight = insights.for_build(data, target)
    assert insight["judged_as"] == {"job": "lab-chaos", "build": "3"}
    assert insight["health"]["comparable_builds"] == 7
    assert "lab-chaos #3" in insights.lines(insight)[0]
    assert "judged against lab-all's builds" in insights.lines(insight)[0]


def test_save_needs_s3(tmp_path, capsys):
    sub = tmp_path / "1"
    sub.mkdir()
    (sub / "telemetry.json").write_text(json.dumps(doc(1)), encoding="utf-8")
    assert main(["insights", "--history", str(tmp_path), "--save"]) == 1
    assert "only with --history s3" in capsys.readouterr().err



