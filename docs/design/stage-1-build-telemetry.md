# Stage 1 design: build telemetry in the evidence zip

Status: **built** (revision 3: as implemented in `telemetry/`). Part of a three-stage plan:

1. **Build telemetry** (this document): each build's results also become structured, reusable data.
2. **Observability**: Prometheus and Grafana (outline in section 12).
3. **Machine learning**: anomaly detection, duplicate tests, insights for stakeholders (outline in section 13).

Changes from revision 1: the telemetry goes **inside the evidence zip** as one JSON file, instead of Parquet files
in new S3 areas. That means no new S3 areas, no IAM or CloudFormation change and no new package in this stage,
and no catch-up job. The ML data store and its IAM change move to stage 3.

Changes in revision 3, found while building it:
- Waits are measured at the **innermost** "Wait …" keyword only, with the keyword around it as context,
  because the wait keywords are nested and counting each would count the same wait twice.
- The Xray key pattern follows the Jira project in `XRAY_PROJECT_KEY` (default SCRUM).
- A merged report keeps no start time for the whole run, so the build's start is the first test's start.

## 1. Purpose

Today each build uploads one evidence zip to S3: the Robot results and a manifest with every file's SHA-256, kept
unchanged for 180 days. That is right for audits, but the data inside it cannot be reused without parsing each
build's `output.xml` by hand. That data is which tests ran, how long each took, and how long the pipeline took to
deliver a message.

Stage 1 adds one file to the zip, **`telemetry.json`**. It holds the build's results as three simple tables:
`tests`, `waits` and `builds`. It is listed in the manifest with its own SHA-256, so the data that stages 2 and 3
build on is protected and traceable like the rest of the evidence. A small reader turns telemetry from any number
of zips into pandas tables.

**In scope:**
- the telemetry file and its schema;
- the contract checks;
- writing it in Jenkins and in local previews;
- a reader that also handles older zips without telemetry;
- tests and documentation.

**Not in scope:**
- Prometheus metrics (stage 2 fills the field reserved for them);
- the ML data store, models and insights (stage 3);
- any change to S3, IAM or CloudFormation.

## 2. Principles

| Principle | What it means here |
|---|---|
| One object per build | The evidence zip stays the only thing uploaded. The telemetry travels inside it |
| Telemetry is evidence | It is listed in `manifest.json` with its SHA-256, and `evidence-verify` checks it like any other file |
| Derived and reproducible | It is built from `output.xml` alone, and names the SHA-256 of the `output.xml` it came from. It can always be rebuilt |
| A contract before writing | The file is written only if every check passes. Otherwise there is no telemetry for that build, and the evidence is uploaded as before |
| Never at the evidence's expense | A telemetry problem gives a **warning** and leaves the build's result unchanged |
| No secrets, no personal data | The evidence secret scan covers `telemetry.json`. It holds test names, timings and results only |
| Local never uploads | Locally it is built for previews. Only Jenkins uploads |

## 3. Where it fits in a build

```
Robot report ─> Publish to Xray ─> Publish evidence
                                     1. build telemetry   results/<suite>/telemetry.json   (new, warning on failure)
                                     2. secret scan        every file, telemetry included   (unchanged)
                                     3. manifest + zip     telemetry.json listed with SHA-256 (unchanged code)
                                     4. upload + delete check                               (unchanged)
```

- Step 1 is a new command, `python -m telemetry build --suite <suite|all>`. It runs just before the evidence
  upload, and its Jenkins step is wrapped so that a failure is logged as a warning and the build carries on.
- Steps 2 to 4 need no change: the evidence package already collects every file in `results/<suite>/`, so
  `telemetry.json` is scanned, listed and zipped automatically.
- The command first deletes any old `telemetry.json`, so a failed run can never leave last build's file to be
  uploaded. (Jenkins' Setup stage also clears `results/`.)

Inside the zip:

```
evidence-lab-all-20-<commit>.zip
    all/output.xml, all/log.html, all/report.html, all/xray-result.json
    all/telemetry.json        new
    manifest.json             lists telemetry.json with its size and SHA-256
```

## 4. `telemetry.json` (schema version 1)

```json
{
  "schema_version": 1,
  "source": {"output_xml": "all/output.xml", "sha256": "…"},
  "build": { … one object, section 4.3 … },
  "tests": [ … one object per test, section 4.1 … ],
  "waits": [ … one object per "Wait …" keyword call, section 4.2 … ]
}
```

The `build` object also carries the build fields every table shares: `job`, `build`, `commit`, `environment`,
`test_plan` and `build_time` (UTC). These come from the evidence package's existing `build_info`, so the
telemetry and the manifest agree.

### 4.1 `tests`: one entry per test

| Field | Type | From `output.xml` | Example |
|---|---|---|---|
| `suite` | string | top-level suite | `Kafka pipeline` |
| `test_id` | string | Robot id | `s1-s3-t12` |
| `test_name` | string | name | `TC009: Dead Letter Topic Receives Tampered Message` |
| `xray_key` | string or null | the `SCRUM-n` tag | `SCRUM-64` |
| `tags` | list of strings | the other tags | `["kafka", "security", "dlt"]` |
| `status` | string | PASS, FAIL or SKIP | `PASS` |
| `started` | string (UTC time) | status start | |
| `elapsed_s` | number | status elapsed | `2.41` |
| `failure` | string or null | the failure message, first 500 characters | |

### 4.2 `waits`: one entry per innermost "Wait …" keyword

The tests rarely use *Wait Until Keyword Succeeds*: they wait inside the Python libraries. Those waits are the
most useful measurement in the lab, because they are the **pipeline's delivery time**. For example, *Wait For
Kafka Messages In Elasticsearch* measures the path from Kafka through the consumer to Elasticsearch.

The wait keywords are nested: for example *Wait And Verify Message Count* and *Wait For Employee Event* call
*Wait For Kafka Messages In Elasticsearch*, which does the waiting. Only the **innermost** wait is recorded, the
real measurement, with the keyword around it in `parent_keyword`. The latest `lab-all` run has 17:

| Keyword | Waits | Called from |
|---|---|---|
| Wait For Kafka Messages In Elasticsearch | 13 (0.07 to 2.4 seconds locally) | Verify Messages In Elasticsearch, Wait For Employee Event, or a test directly |
| Wait For Dead Letter Message | 4 (2.5 to 3.2 seconds locally) | Message With Signature Problem Should Be Dead Lettered |

| Field | Type | Meaning |
|---|---|---|
| `test_id`, `xray_key` | string | the test it belongs to |
| `keyword` | string | the keyword's name |
| `parent_keyword` | string or null | the keyword it was called from, which tells, for example, an end-to-end wait from a Kafka one |
| `elapsed_s` | number | how long the wait took, which is the delivery time |
| `polls` | integer | how many checks it needed: "waiting for…" messages logged during the wait, plus 1; for *Wait Until Keyword Succeeds*, its attempts |
| `status` | string | PASS, or FAIL if it timed out |

The rule is **any keyword whose name starts with `Wait` and that calls no other `Wait` keyword**, so a new wait
keyword is measured without code changes.

### 4.3 `build`: one object per build

| Field | Type | Meaning |
|---|---|---|
| `started` | string (UTC time) | when the run started (for a merged report, its first test's start) |
| `passed`, `failed`, `skipped` | integer | the Robot totals |
| `elapsed_s` | number | the whole run |
| `suite_elapsed` | object | per suite, for example `{"Kafka pipeline": 76.2}` |
| `parallel_tests` | integer or null | the Pabot setting (`PARALLEL_TESTS`), which explains changes in timing; null when not known (local runs) |
| `xray_test_execution` | string or null | for example `SCRUM-129` |
| `robot_version` | string | from `output.xml` |
| `service_metrics` | object or null | **reserved for stage 2**: a Prometheus summary of the run |

The file is about 24 kB for the 56 tests of `lab-all`, and a few kB inside the zip.

### 4.4 The contract (checked before writing)

- Every required field is present, with the right type.
- `status` is PASS, FAIL or SKIP, and `elapsed_s` is zero or more.
- An `xray_key`, if present, is a key of the Jira project (`XRAY_PROJECT_KEY`, default SCRUM), such as `SCRUM-64`.
- `source` names the `output.xml` and its SHA-256, and `schema_version` is 1.
- The number of `tests` entries, by status, agrees with the totals in `build`.

If any check fails, no file is written, the log says which check and which test failed, and the build gets a
warning. Secrets are not a contract check: the evidence secret scan finds them, as for any file, and then
nothing is uploaded.

## 5. Lineage

```
output.xml ──(sha256 in telemetry.json "source")──> telemetry.json
      │                                                  │
      └───────── both listed in manifest.json with their SHA-256 ─────────┘
                                   │
                    evidence zip (its SHA-256 in the build log)
                                   │
              stage 3: ML dataset → model → insight, each naming what it came from
```

The telemetry names the exact `output.xml` it was built from, and both sit in the same zip under the same
manifest. A later ML result can therefore be traced back to the evidence that produced it.

## 6. The reader (for stages 2 and 3, and for people)

```python
from telemetry import read
data = read.from_folder(r"C:\Users\<you>\Downloads\evidence")   # downloaded zips
data = read.from_s3(bucket, prefix="evidence/lab-all/")         # in Jenkins, which has the AWS key
data.tests, data.waits, data.builds                             # pandas DataFrames
```

- **It handles every zip in the bucket.** Builds without `telemetry.json` (those from before stage 1, including
  the older ones uploaded as loose files) are parsed from their `output.xml` with the same code. So the history
  is available from the first build in S3, without writing anything.
- **It reads `evidence/` only**, which Jenkins' key can already list and read: no IAM change.
- **It doesn't keep data of its own.** Persisting ML's working data is stage 3's `ml/` store (section 13).

## 7. Commands

| Command | What it does |
|---|---|
| `python -m telemetry build --suite all` | writes `results/all/telemetry.json` from `results/all/output.xml` (Jenkins and local) |
| `python -m telemetry summary <target>` | summarises a suite's last results, an evidence zip, a `telemetry.json`, or a folder of zips |
| `.\run.ps1 telemetry <suite \| zip \| folder>` | builds or reads telemetry and prints a summary: totals, slowest tests, waits per keyword with min, median and max |
| `.\run.ps1 evidence-preview <suite>` | as now, and now builds the telemetry first, so the preview zip shows exactly what Jenkins would upload |

## 8. Changes

| File | Change |
|---|---|
| `telemetry/` (new package) | `build.py` (from `output.xml`), `contract.py`, `read.py`, `__main__.py` |
| `telemetry/tests/` (new) | unit tests, section 10 |
| `jenkins/lab-pipeline.groovy` | Publish evidence: the telemetry step before the upload, as a warning on failure |
| `run.ps1` | the `telemetry` command, and `evidence-preview` builds telemetry first |
| `infra/README.md`, `jenkins/README.md`, technical guide | what the zip contains, and a new "Build telemetry" section |
| S3, IAM, CloudFormation, `requirements.txt` | **no change** |

The evidence package needs no change: it already includes every file in `results/<suite>/`.

## 9. Security

- No new credentials, permissions or S3 areas.
- `telemetry.json` goes through the same secret scan as every evidence file. A failure message holding a secret
  stops the upload, as for a log.
- No personal data: test names, tags, timings and results only. Employee data from the gRPC tests is not copied,
  and failure messages are cut to 500 characters.

## 10. Tests and checks

- **Unit tests** (unittest, as in `evidence/tests`) on a small `output.xml` fixture with:
  - a failed test, a skipped test, and a test without an Xray key;
  - waits that passed and one that timed out, with "waiting for" messages;
  - suites of different lengths.

  They check:
  - the three tables and their values;
  - each contract rule;
  - that no file is written when a check fails, and that an old file is removed;
  - the `source` SHA-256;
  - the reader on a zip with telemetry, a zip without it (from `output.xml`), and a folder of loose files.
- **Local:** `.\run.ps1 telemetry all` on real results, then `evidence-preview` and `evidence-verify` on the
  preview zip, which must show `all/telemetry.json` as OK.
- **Jenkins:** one `lab-all` build. The log shows the telemetry summary, and the downloaded zip passes
  `evidence-verify` with `telemetry.json` listed.

## 11. Effort and order

About **half a day**:

1. The package and unit tests.
2. The local check on real results.
3. The pipeline step, then a `lab-all` build from you, which I check.
4. Documentation.

---

## 12. Outline: stage 2, observability (for later design)

- **Prometheus** collects live metrics:
  - the gRPC server: calls, errors and latency per RPC, using `prometheus_client` and an interceptor;
  - the Java consumer: messages consumed, dead-letter messages by reason, Elasticsearch write time, using
    Micrometer;
  - Kafka consumer lag and Elasticsearch health, through exporters with read-only identities;
  - Jenkins builds, through the Prometheus plugin.
- **Pushgateway** receives each build's test metrics, and in stage 3, its ML scores.
- **Grafana** dashboards, kept as code: service health, pipeline flow (delivery time, dead-letter rate), test
  trends, and an **ML Insights** dashboard that fills in during stage 3. Alert rules cover live problems.
- **Bridge to stage 1:** at the end of a build, a PromQL summary of the run fills `build.service_metrics` in
  `telemetry.json`, so the history of service behaviour is kept in the evidence.
- Everything is bound to 127.0.0.1, with passwords in the lab secrets file, as an optional Docker Compose
  profile (`observability`).

## 13. Outline: stage 3, machine learning (for later design)

**ML keeps its own data**, because the evidence zips are deleted after 180 days. Each zip is read once, when its
build is new:

```
evidence/…zip  ──read once──>  ml/datasets/<job>/<snapshot id>.json   ML's history, a new snapshot each time (2 years)
                                 └─train──> ml/models/<model>/<version>/   model + model card (2 years)
                                              └─score──> ml/insights/<job>/<build>.json  results (2 years)
```

- Snapshot ids are calculated from their contents, and older snapshots are kept, so a model names the exact
  data it learnt from.
- This needs **one CloudFormation update** (add and read rights on `ml/*`, 2-year retention, delete still
  denied), applied by you at the start of stage 3.
- **Models:**
  - Isolation Forest (unsupervised anomaly detection) on build features from `telemetry.json` and, from stage
    2, service metrics;
  - sentence embeddings with hierarchical clustering, for duplicate and overlapping tests.
- **Evaluation:** an injected slowdown for the anomaly model; the 8 tests removed by human review as ground truth
  for the duplicate detector (precision and recall).
- **Governance:** model registry, lineage from insight to model to dataset to evidence, model cards, drift
  checks and retraining.
- **Sharing the results**, each where its audience already looks:

| Audience | Where | What |
|---|---|---|
| Engineers | Jenkins build page | one-line verdict, with a link to an HTML insights report |
| QA leads and stakeholders | the Xray Test Execution's description | verdict, flagged tests and the reason for each |
| Trends | Grafana ML Insights dashboard | anomaly score over builds, delivery-time trends, flaky and duplicate tests |
| Auditors | the evidence zip | `insights.json` and the model version |
| Test owners | a review list, decisions kept in `ml/reviews.yml` | duplicate candidates; their decisions become labelled data (human in the loop) |

- Grafana is reachable only on this PC (127.0.0.1), which is why Xray and Jira are the main channel for
  stakeholders.
