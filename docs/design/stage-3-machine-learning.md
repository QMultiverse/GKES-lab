# Stage 3 design: machine learning on the lab's own data

Status: **built** (revision 2: as built, with the 8 recommended decisions of section 23, chosen on 26 Dec 2026;
how to use it: `ml/README.md`; where the build differs from this design, and the first results: section 25).
Part of a three-stage plan:

1. **Build telemetry** (done): each build's results as data, in the evidence zip
   (`docs/design/stage-1-build-telemetry.md`).
2. **Observability** (done): live metrics, dashboards, alerts, and a summary of each run's service behaviour
   (`docs/design/stage-2-observability.md`).
3. **Machine learning** (this document, built): a test-intelligence layer, proven on labelled data.

Sections 1 to 24 are the design as approved, with **As built** notes where the build differs. Figures such as
"Amount now" describe the data when the design was written (lab-all builds up to 21).

## 1. Purpose

Stage 3 turns the lab's build evidence into a test-intelligence layer. It answers nine questions that pass or
fail cannot: is this build healthy, when did it change, which component caused it, which tests are flaky or
redundant, what to run first, how long it will take, why a test failed, and what is untested.

The lab already has a real case. Build lab-all #21 passed all 56 tests, yet its pipeline was about 20 times
slower than a local run:

| Measure (95th percentile) | Local run | lab-all #21 |
|---|---|---|
| Kafka to indexed | 0.35 s | 7.8 s |
| Elasticsearch bulk write | 0.18 s | 5.9 s |
| gRPC call | 0.02 s | 0.37 s |
| Largest consumer lag | 1 | 6 |

The PC had just woken from standby with 0.4 GB of memory free. Stage 3 would mark that build unusual, name the
bulk write as the most likely cause, and keep it out of the baseline.

The lab is a fit for this work because it controls its own failures. A fault switch and a set of planted code
defects (mutants) produce builds whose cause is known in advance. Every model is scored against that labelled
data before its results are trusted, which most test-analytics tools cannot do.

## 2. Principles

| Principle | What it means here |
|---|---|
| Labelled before trusted | Each model is scored on builds whose cause is known (fault switch, mutants, the 8 tests removed by review). The scores are published, good or bad |
| Advisory | Results inform; they never change a build's result. Gating is a later decision, made on measured false-alarm rates |
| Calibrated | Scores come with a probability or interval (conformal p-values, credible intervals), so a reader knows how sure the model is |
| Explained | Each flag names the figures or evidence behind it in plain words |
| Traceable | Prediction → model version → dataset snapshot (content hash) → evidence zips (SHA-256). Nothing is overwritten |
| Local | Models run on this PC and the Jenkins agent. No AI service, no API key; data never leaves the lab |
| Measure before model | Exact checks (coverage, traceability) stay exact. Statistics where data is small; ML once there is enough |
| Never at the tests' expense | An ML problem gives a warning, as with telemetry and observability |

## 3. The data

| Source | What it holds | Amount now |
|---|---|---|
| Evidence zips in S3 | output.xml per build; telemetry.json from build 20; service_metrics from build 21 | lab-all 15–21 plus health checks; kept 180 days |
| telemetry.json | per test: suite, Xray key, tags, status, time, failure text; per wait: keyword, time, polls; per build: totals, Pabot setting, commit | 56 tests and 17 waits per lab-all build |
| service_metrics | gRPC calls, errors, p95; records read and indexed; dead letters by reason; lag; bulk and delivery p95; Elasticsearch status | from build 21 |
| Robot suites and git history | each test's name, documentation, tags and keyword calls; the files each commit changed | 56 tests now, 64 before commit 3c6e83e |
| Service logs | gRPC server and consumer log lines, captured per run | new: archived from stage 3 on |
| Human decisions | commit 3c6e83e removed 8 tests as redundant (SCRUM-27, 33, 43, 44, 58, 60, 61, 70); later decisions in ml/reviews.csv | 8 labelled duplicates |

Three limits shape the plan:

- **Few comparable builds.** Builds before 18 tested Kafka through Python, and the Pabot setting varies. About 4
  lab-all builds are comparable today; Isolation Forest needs about 20.
- **Few real failures.** Recent builds all passed. The chaos benchmark and the mutants supply labelled failures
  and slowdowns.
- **Evidence expires after 180 days.** ML keeps its own two-year history in S3.

## 4. Architecture

```
 Jenkins jobs                                   S3 evidence/, 180 days
 lab-all: every build          ── uploads ──►   one zip per build
 lab-chaos: labelled faults                     telemetry and service metrics
 lab-mutation: planted defects, on demand       logs and failure text
                                                          │ new builds, read once
                                                          ▼
 S3 ml/ store, 2 years       ◄── reads, writes ──►  ML insights stage
 datasets named by content hash                     health, change points, root cause
 models with model cards                            flaky, redundant, test value, run time
 insights for every build                           failure triage, coverage, traceability
        ▲                                                 │ advisory results
        │               ┌─────────────────┬───────────────┼─────────────────┐
        │               ▼                 ▼               ▼                 ▼
        │        Jenkins build      Xray execution   Grafana dashboard   Review list
        │        description line   ML insights      ML Insights         people decide
        │        HTML report        section          trends              ml/reviews.csv
        └───────────────── decisions become ground truth ───────────────────┘
```

## 5. The use cases at a glance

Core works from the first builds; Advanced needs the chaos benchmark; Frontier needs mutation runs
(lab-mutation; designed as nightly, built to run on demand).

| Use case | Question it answers | Method | Proven by | Tier |
|---|---|---|---|---|
| UC1 Build health | Is this build normal, and why not? | Robust statistics, then Isolation Forest; conformal p-values; per-feature attribution | Chaos benchmark: detection rate and false alarms | Core |
| UC2 Regression timeline | When did a test or the pipeline change, and which commits are suspects? | Bayesian online change-point detection; commit-range attribution | Faults switched on and off at known builds | Advanced |
| UC3 Root-cause ranking | Which component most likely caused it? | Anomaly scores spread over the service dependency graph (personalised PageRank) | Chaos benchmark: top-1, top-3 | Advanced |
| UC4 Flaky tests | Which tests fail by chance, and how sure are we? | Bayesian Beta-Binomial per test, credible intervals; same-commit reruns | Reruns of the same commit | Core |
| UC5 Redundant tests | Which tests check the same thing? | Text similarity (TF-IDF or embeddings) plus a behavioural fingerprint from mutants; set-cover minimisation | The 8 tests removed in 3c6e83e: precision and recall | Core, then Frontier |
| UC6 Test value and order | Which tests catch most defects, and what should run first? | Mutation score per test; change-aware prioritisation | APFD on mutant builds | Frontier |
| UC7 Run time and timeouts | How long will this run take, and are the wait timeouts right? | Quantile regression with conformal intervals; Pabot schedule simulation; data-driven timeouts | Error and interval coverage on new builds | Advanced |
| UC8 Failure triage | Why did it fail, and have we seen this before? | Failure-text clustering; log template mining (Drain) | Labelled faults and mutants: purity, match rate | Advanced |
| UC9 Coverage and traceability | What is untested, and what is unlinked in Xray? | Exact checks, not ML | The proto, the verifier and Xray | Core |

## 6. UC1 Build health: is this build normal?

Each build gets a health score, a calibrated p-value and the reasons, compared only with builds of the same job
and Pabot setting.

**Features (about 40 per build):** time (total, per suite, five slowest tests); pipeline (median and maximum of
each wait keyword, polls); stability (failed, skipped, retried); services (gRPC calls, error share, p95; records
read against indexed; dead letters by reason; lag; bulk and Kafka-to-indexed p95); host (free memory and CPU
load at the start of the run, new in telemetry, so a busy PC is told apart from a slow service).

**Three layers:**

1. **Robust statistics, from 5 builds.** Median and MAD per feature and per test. A flag needs a robust z-score
   above 3.5 and a real difference (at least 2 s and 50% for times).
2. **Isolation Forest, from 20 builds.** Catches builds where several figures are each a little off. Rolling
   window of the last 50 builds, fixed random seed.
3. **Conformal calibration.** The score becomes a p-value against held-out normal builds ("fewer than 2% of
   normal builds look this unusual"). The threshold is a chosen false-alarm rate.

**Explanations:** the three features that moved most, in plain words. With decision 1, SHAP values.

**Clean baseline:** fault builds are never trained on; reset points (for example build 18) in
`ml/baselines.csv`; a drift check (population stability index) turns lasting shifts into reset points.

**As built:** about 25 build figures (total and per-suite time, failed, skipped, extra polls, median and maximum
of each wait keyword, the service figures, free memory at the start), plus each test's time compared on its own.
Host CPU load is not recorded, only free memory. The explanation is the robust z-scores of the figures that
moved most (no SHAP, decision 1). Isolation Forest: 100 trees, seed 7, last 50 builds, a feature used when 80% of
the history has it. The drift check was not built: UC2's change points show lasting shifts, and a person adds
the reset point to `ml/baselines.csv`. Builds are compared within (job, Pabot setting, reset segment); lab-chaos
builds are judged against lab-all's.

## 7. UC2 Regression timeline: when did it change?

- **Bayesian online change-point detection** (Adams and MacKay, 2007) over each test's time, each wait keyword
  and each service figure: after every build, the probability that a new regime started.
- **Reported** when that probability passes 0.8 and the level differs by a real amount (UC1 thresholds).
- **Commit attribution:** commits between the last build before and the first after, from git log, ranked by
  whether they touched the component behind the series.
- **Output:** "Kafka TC009 has taken 4.2 s since build 34 (2.9 s before; 93% probability). Suspect commits: …".

About 60 lines of NumPy; useful with few builds, because it judges change within one series.

**As built:** expected run length 50 builds, a series needs 6 builds, and a change is reported only once 2
builds have come after it. The commit list comes from `git log`, commits touching the series' component first.

## 8. UC3 Root-cause ranking: which component?

- **Dependency graph**, written once: test runner → gRPC server → Kafka → consumer → Elasticsearch, with the host
  (CPU, memory) under all of them; each component with its own metrics.
- **Anomaly score per metric** from UC1's statistics.
- **Personalised PageRank** walks the graph backwards from the symptoms, weighted by how strongly each
  component's metrics moved with them (the approach of microservice root-cause research such as MicroRCA).
- **Output:** "1. host memory (0.52): 0.4 GB free; 2. Elasticsearch (0.31): bulk p95 30×; 3. consumer (0.11)".

Scored on the chaos benchmark (top-1, top-3) against a naive baseline, the component whose metric moved most. If
PageRank does not beat it, the results say so and the baseline is used.

## 9. UC4 Flaky tests: chance or broken?

- **Bayesian Beta-Binomial per test:** failure rate with a 90% credible interval, for example "3% (0.6–9%) over
  34 builds".
- **Flaky:** passed and failed on the same commit, or failures scattered rather than clustered after a change point.
- **Broken:** failures that start at a change point and continue go to UC2 and UC3.
- **Near-flaky:** tests that pass but often need many polls in a wait keyword.

Jenkins can rerun the same commit on request. A flaky test is listed for its owner, never fails a build.

**As built:** Jeffreys prior, Beta(0.5, 0.5). Verdicts: *broken* (2 or more failures running up to the latest
build), *failing* (failed in the latest build only, too early to tell), *flaky* (passed and failed on one
commit, or failures scattered), *failed once* (one failure, passes since), *near-flaky* (median polls of 3 or
more). Builds with a fault or mutant switched on, and skipped tests, are left out.

## 10. UC5 Redundant tests: same words, or same behaviour?

**Signal 1, what the test says (NLP):** name, documentation, tags and keyword sequence (Robot Framework's
parser); TF-IDF vectors (or embeddings, decision 1); cosine similarity; agglomerative clustering.

**Signal 2, what the test does (mutation fingerprint):** about 15 hand-written mutants in the gRPC server and the
consumer behind `LAB_MUTANT` (off by default), for example: search ignores the department filter; a missing
employee returns INTERNAL instead of NOT_FOUND; the consumer drops a field, writes to the wrong index or skips
the expiry check. A nightly job runs the suites once per mutant; each test's row of the kill matrix is its
behavioural fingerprint.

**As built:** 18 mutants (`mutation/mutants.json`): 12 in the gRPC server (g01 to g12) and 6 in the consumer (c01
to c06). lab-mutation runs on demand (about an hour), once with no mutant and once per mutant. Two tests count
as the same behaviour when their fingerprints have a Jaccard similarity of 0.8 or more; a text pair whose
fingerprints are below 0.5 is cleared. Text similarity: TF-IDF over name and documentation (counted twice),
tags and keyword calls, pairs at cosine 0.5 or more.

**Combining:** strong candidates where both signals agree; weaker ones listed with the reason. **Greedy set
cover** finds the smallest set of tests that still catches every mutant the full suite catches, with its run
time: evidence for a person, never an automatic cut.

**Proof:** run on the suites before commit 3c6e83e (64 tests), scored against the 8 tests review removed:
precision, recall and the precision-recall curve. Limits written into the results: 8 positives is small, and
some removals had other reasons (the Logstash test went because Logstash was gone).

## 11. UC6 Test value and order: what to run first?

- **Mutation score** per test and per suite: the lab's real test-strength figure.
- **Test value:** mutants caught per second, next to flakiness and redundancy.
- **Change-aware order:** changed files map to components; tests that kill mutants there run first, then by
  value per second.
- **APFD** on mutant builds against today's order and a random order.

Advice at first; a change-aware smoke set first in Jenkins is a later decision.

**As built:** the order is most new mutants per second first, scored by APFD against today's order and 200
random orders, each mutant left out of the order it is scored on. The change-aware order (changed files to
components) was not built.

## 12. UC7 Run time and timeouts

- **Per-test duration model:** gradient-boosted quantile regression (10th, 50th, 90th percentiles), conformally
  calibrated so the 80% interval holds 80% of new runs.
- **Pabot schedule simulation** for 1, 2, 4 and 8 processes: "Pabot 4: 3m10s (2m50s–3m40s); Pabot 8: 2m55s, not
  worth the memory".
- **Data-driven timeouts:** each "Wait…" keyword's timeout against its measured delivery-time distribution; a
  proposed value with its margin, for a person to apply.
- **Early warning:** a build past its 90th-percentile prediction at halfway is noted in the log.

Scored by median absolute error and interval coverage on new builds.

**As built:** needs 6 comparable builds; the newest 30% calibrate the interval. Simulated Pabot time plus the
measured setup time gives the build time per process count; the end-to-end suite always runs in one process.
Proposed timeout: 3 times the slowest delivery seen, rounded up to 5 s, at least 10 s; the current timeouts are
read from the `wait_for_*` defaults in the libraries. The early warning at halfway was not built.

## 13. UC8 Failure triage

- **Failure-text clustering:** messages normalised (IDs, times, ports, paths masked), TF-IDF, clustered; new
  failures matched to past clusters with builds, Xray keys and fixes from `ml/reviews.csv`.
- **Log template mining (Drain):** gRPC and consumer logs reduced to templates; new or surging templates flagged
  with an example line.
- **Linked signals:** failure cluster, surging template and UC3's top component shown together.

Scored on labelled builds: cluster purity and how often the top match names the right cause. Logs are scanned
for secrets before storage.

**As built:** failures cluster at cosine 0.5 (average linkage). A template is surging at 3 times its usual count
and at least 5 more. `run.ps1` saves the gRPC server's log and the consumer's (`docker logs --since` the run's
start) to `results\<suite>\logs\`; telemetry keeps the top 50 templates per source, with times, IDs, addresses
and numbers masked (`build.log_templates`). No automated secret scan was built: the services mask secrets in
their own logs, and a check of the saved logs found no secret values.

## 14. UC9 Coverage and traceability: exact checks

| Check | How | Shows today |
|---|---|---|
| gRPC methods and status codes | the proto's RPCs against calls made, by method and code (`service_metrics.grpc_by_method`, new) | no test receives INVALID_ARGUMENT; the service does not validate input |
| Dead-letter reasons | the verifier's 4 reasons against those produced | unknown-key is never produced by a test |
| Kafka refusals | denials triggered against configured principals and operations | which denials are untested |
| Mutants survived (UC5) | mutants no test catches | behaviour no test checks |
| Robot and Xray | tests with keys against Xray Tests, Sets, Plan, Executions | tests without a key; the 8 removed tests still in Xray |

**As built:** the Robot and Xray check finds tests without a key and keys used twice in every build; the
comparison with the project's Xray Tests runs only on request (`ml gaps --xray`, which reads Xray).

## 15. The chaos benchmark

A new Jenkins job, lab-chaos, runs the suites with one fault switched on. The fault is a job parameter, off in
every other job, logged and recorded in telemetry as `build.fault_injection`.

| Scenario | How it is injected | Component (label) | Intensities |
|---|---|---|---|
| Consumer slow | `INJECT_CONSUMER_DELAY_MS` before each bulk write | consumer | 200 ms, 1 s |
| gRPC slow | `GRPC_INJECT_DELAY_MS` on each call | gRPC server | 50 ms, 300 ms |
| Elasticsearch paused | `docker pause` mid-run | Elasticsearch | 10 s, 30 s |
| Elasticsearch starved | `docker update --cpus` | Elasticsearch | 0.5, 0.25 CPU |
| Kafka paused | `docker pause` mid-run | Kafka | 5 s, 15 s |
| Dead-letter flood | extra unsigned and expired messages | consumer (security) | 50, 500 messages |
| Host memory pressure | a helper process holds memory | host | 4 GB, 8 GB |

7 scenarios × 2 intensities × 2 repeats = 28 builds, about 4 hours. Plus 15 mutant builds a night (lab-mutation),
plus real incidents labelled by hand in `ml/labels.csv` (build 21: host). Some faults make tests fail; that is
intended.

**As built:** one switch, `LAB_FAULT=<scenario>:<intensity>` (for example `es-pause:30`; `chaos/__init__.py`),
the lab-chaos job's `FAULT` choice. The gRPC server and the consumer read it for the two delays; `python -m
chaos`, run by `run.ps1` around the tests, does the rest. The pauses start 30 s into the tests; host memory
pressure always leaves 1.5 GB free. lab-chaos stops the background services after its tests, never publishes
to Xray, and names the build after its fault (for example "#5 es-pause:30"). Mutation runs are one lab-mutation
build on demand (19 runs: no mutant, then 18 mutants), not nightly.

## 16. Evaluation plan

| Use case | Measure | Baseline to beat | Target |
|---|---|---|---|
| UC1 | detection on chaos builds; false alarms on normal builds | robust statistics alone | ≥ 90% detected at high intensity; ≤ 5% false alarms |
| UC2 | builds from fault start to detection; commit range correct | 3-build moving average | within 2 builds |
| UC3 | top-1 and top-3 accuracy | component whose metric moved most | top-1 ≥ 70%, top-3 ≥ 90% |
| UC4 | flaky tests found on reruns | any failure counts as flaky | no broken test called flaky |
| UC5 | precision and recall on the 8 removed tests | text similarity alone | recall ≥ 6 of 8 at precision ≥ 50% |
| UC6 | APFD on mutant builds | today's order; random | higher than both |
| UC7 | median absolute error; 80% interval coverage | last build's time | error < 10%; coverage 75–85% |
| UC8 | cluster purity; right cause first | exact message match | ≥ 70% |

Targets are set before the experiments; a missed target is reported with the reason.

**As built:** `python -m ml evaluate` (lab-ml-train) scores every use case with its counts; nothing is claimed
from fewer than 5 cases. A chaos build is judged against the normal builds of the same Pabot setting before it.

## 17. Data store, governance and human review

| S3 area | Holds | Kept |
|---|---|---|
| evidence/ | each build's zip, unchanged | 180 days |
| ml/datasets/\<job\>/\<sha256\>.json | history: tests, waits, builds, service metrics, kill matrix, labels; each zip read once | 2 years |
| ml/models/\<model\>/\<version\>/ | model file, SHA-256, model card | 2 years |
| ml/insights/\<job\>/\<build\>.json | what ML concluded about each build | 2 years |

**Bucket change (by you, in the AWS console):** add, read and list on `ml/*`; 730-day lifecycle on `ml/`; delete
stays denied.

**Governance:** model card per model (purpose, data, features, settings, evaluation, limits, commit); lineage
from insight to model to dataset to evidence zip; fixed seeds; models retrained each run, a stored model loaded
only after its SHA-256 is checked (pickles can run code); drift check every build. The same headings as model
risk management in banking, without claiming the lab meets any regulation.

**Human review:** candidates from UC4, UC5 and UC9 go to a review list; decisions (keep, merge, remove, fix) go
into `ml/reviews.csv` and become ground truth. Nothing is changed automatically.

**As built:** two more areas, `ml/mutation/<job>/` (the latest kill matrix) and `ml/evaluations/` (each
evaluation and the latest). No model files are stored: every model is refitted from the dataset in each run
(seconds at this size), and `ml/models/<model>/<version>/` holds its model card. The SHA-256 check before
loading a stored model is in place for when one is. The review list (`ml review`) covers flaky, redundant and
low-value tests, survived mutants, timeouts more than twice the proposal, and coverage gaps; rows already
decided in `ml/reviews.csv` are not proposed again.

## 18. Sharing the results

| Audience | Where | What |
|---|---|---|
| Engineers | Jenkins build | description line and archived HTML insights report |
| QA leads | Xray Test Execution | "ML insights" section: verdict, likely cause, flagged tests, model version |
| Trends | Grafana "ML Insights" | health score, change points, flaky rates, mutation score, predicted against actual run time |
| Test owners | review list | flaky, redundant, low-value tests, survived mutants, proposed timeouts |
| Auditors | S3 ml/insights/, model cards | conclusions with model and data versions |

**As built:** Jenkins archives `results/<suite>/ml-insights.json` and `ml-insights.html` (Jenkins' default
security policy shows the page without its styling). Xray gets an **ML insights comment** on the build's Test
Execution (Jira REST, the `jira-api` credential), not a section of the execution itself; a link in it opens the
HTML page. Grafana's ML Insights dashboard (12 panels) reads `lab_ml_*` gauges pushed to Pushgateway in their
own group (`source="ml"`), so the build's telemetry is never replaced.

## 19. Pipeline, jobs and commands

| Where | What runs | When |
|---|---|---|
| lab-all, stage "ML insights" after Publish evidence | update dataset, score the build (UC1–4, UC7–9), report | every build; problems are warnings |
| lab-chaos (new) | suites with one fault | on demand |
| lab-mutation (new) | suites once per mutant; kill matrix | nightly or on demand, about 1 hour |
| lab-ml-train (new) | retrain, full evaluation, model cards, results document | weekly and after chaos or mutation runs |

Local commands read S3 but never write to it or to Xray: `ml status`, `ml insights <suite or zip>`,
`ml redundant [--before <commit>]`, `ml evaluate`, `ml gaps`, `ml mutants`.

**As built:** lab-mutation runs on demand, not nightly. lab-ml-train does not retrain (every build's ML insights
stage refits the models): it runs `ml evaluate` and `ml review` on the history in S3 and keeps the scores and
model cards, weekly (`H 6 * * 1`) and after each lab-chaos or lab-mutation build. The commands (`python -m ml`,
or `.\run.ps1 ml ...`) are `status`, `insights`, `gaps`, `headline`, `redundant`, `mutation`, `share`, `review`
and `evaluate`; mutation runs are `.\run.ps1 mutation`. `--save` (S3) is refused outside Jenkins; `share
--push` writes only to the local Pushgateway.

## 20. Security and privacy

- No data leaves the lab; no AI service or API key.
- The Jenkins user gains add, read and list on `ml/*` only; delete stays denied.
- Fault switches and mutants are off by default, exist only in lab-chaos and lab-mutation, are logged and
  recorded, never used as normal training data or published to the regression Test Plan.
- Each mutant is a small branch behind `LAB_MUTANT=<id>`; a unit test checks the unset path is the normal one.
- Logs and failure text are scanned for secrets; pickles are never loaded without a hash check; no personal data.

## 21. Downloads and code changes

| Package (each needs approval) | For | Size |
|---|---|---|
| scikit-learn, scipy, joblib, threadpoolctl | Isolation Forest, TF-IDF, clustering, quantile boosting | about 60 MB |
| drain3 | log template mining | under 1 MB |
| shap (optional, decision 1) | exact attribution for UC1 | about 30 MB |
| sentence-transformers, PyTorch CPU, a small model (optional) | embeddings for UC5 | several hundred MB |

Change points, PageRank, Beta-Binomial, set cover and APFD are written in NumPy.

**As built:** installed scikit-learn 1.10.0, scipy 1.18.1, joblib 1.6.0 and drain3 0.9.11 (`requirements.txt`);
shap and sentence-transformers were not needed (decision 1). The `ml/` modules are dataset, features, baselines,
health, forest, changepoint, rootcause, flaky, redundancy, mutation, runtime, triage, gaps, registry, store,
insights, share, review and evaluate. `xray_publisher ml-insights` adds the Jira comment.

| Area | Change |
|---|---|
| `ml/` (new package) | dataset, features, health, changepoint, rootcause, flaky, redundancy, value, runtime, triage, gaps, registry, report, CLI, tests |
| `ml/baselines.csv`, `labels.csv`, `reviews.csv` | reset points, incident labels, human decisions |
| telemetry | schema 2: `fault_injection`, `mutant`, host memory and CPU, `grpc_by_method`, log template counts |
| gRPC server and consumer | fault switches and about 15 guarded mutants |
| Jenkins | ML insights stage; lab-chaos, lab-mutation, lab-ml-train |
| run.ps1 | `ml` commands; log capture per run |
| xray_publisher | ML insights section |
| Grafana | ML Insights panels |
| infra/evidence-bucket.yaml | `ml/*` rights and lifecycle |
| docs | this design, results document, READMEs, guide chapter |

## 22. Phases and effort

About 10 days of work; most of it goes on the chaos benchmark and the mutants, which make every other result
provable. Each phase ends with working results and tests.

| Step | Phase | Work | Effort |
|---|---|---|---|
| Gate | | decisions made, downloads approved, bucket update applied | |
| 3a | Foundations | ml/ store, telemetry schema 2, robust statistics (UC1), flaky tests (UC4), coverage (UC9) | 2 days |
| 3b | Redundancy by text | Robot parsing, TF-IDF, clustering, scored on the 8 tests removed in 3c6e83e (UC5) | 1 day |
| Gate | | about 20 comparable lab-all builds collected | |
| 3c | Chaos benchmark and models | lab-chaos, Isolation Forest and conformal p-values, change points (UC2), root cause (UC3) | 2 days |
| 3d | Mutants | 15 guarded mutants, lab-mutation, kill matrix, set cover (UC5), test value and APFD (UC6) | 2 days |
| 3e | Run time and triage | run-time intervals and timeouts (UC7); log templates and failure clusters (UC8) | 1.5 days |
| Gate | | chaos benchmark run, mutation job run twice | |
| 3f | Sharing and evaluation | Jenkins, Xray, Grafana and the review list; full evaluation, results document, guide chapter | 1.5 days |

Your steps: approve the downloads, apply the bucket update, keep the PC awake for the collection schedule, and
review the candidate lists.

**As built:** all six phases were built on 26 Dec 2026, in the order 3a, 3b, 3d, 3c, 3e, 3f, without waiting at
the gates: each model reports "collecting: N of M builds" until it has enough data, then switches on by itself.
The gates' data (20 comparable builds, the chaos benchmark, mutation runs) is still to be collected.

## 23. Decisions for you

| # | Decision | Recommended | Alternative |
|---|---|---|---|
| 1 | Text and explanation methods | TF-IDF and simple attribution first; embeddings and SHAP later if the evaluation shows a gain | embeddings and SHAP now |
| 2 | ML history | `ml/` area in S3, 2 years | Jenkins agent only |
| 3 | Normal-build collection | temporary lab-all schedule every 2 hours for 2–3 days, PC kept awake | by hand |
| 4 | Chaos benchmark | lab-chaos with the 7 scenarios | consumer delay only |
| 5 | Mutants | about 15 guarded mutants, nightly lab-mutation | text-only redundancy, no UC6 |
| 6 | Service logs | capture and mine templates (UC8) | failure text only |
| 7 | Gating | advisory only; gating after the evaluation | gate on UC1 from the start |
| 8 | Xray | ML insights section in Test Executions | Jenkins and Grafana only |

**Chosen:** all 8 recommended, on 26 Dec 2026. The collection schedule (decision 3) uses Pabot 4 and publishes
every scheduled build to Xray.

## 24. What can be claimed, and what not

| Claim | Proof point |
|---|---|
| Unsupervised anomaly detection (Isolation Forest) with conformal calibration and feature attribution | detection and false-alarm rates on the chaos benchmark |
| Bayesian online change-point detection with commit attribution | faults detected within 2 builds |
| Graph-based root-cause analysis (personalised PageRank) | top-1 and top-3 accuracy against a naive baseline |
| Bayesian flaky-test detection | credible intervals; same-commit reruns |
| Mutation testing and mutation-based test minimisation (set cover) | kill matrix, suite mutation score, minimal suite |
| NLP similarity and hierarchical clustering for redundant tests | precision and recall on the 8 removed tests |
| Test prioritisation measured with APFD | APFD against today's and a random order |
| Quantile regression with conformal prediction intervals | error and coverage on new builds |
| Log template mining (Drain) and failure clustering | purity and match rate on labelled builds |
| Model governance: registry, lineage, model cards, drift monitoring | a prediction traced to its model, data and evidence zip |
| Chaos engineering for labelled ML evaluation | the benchmark and its results |

**Not claimable:** deep learning, training neural networks, supervised failure prediction at scale, LLM
fine-tuning. Claim it as lab or portfolio work, with the real build counts.

**As built:** every method in this table is built and tested. A claim's proof point counts only once lab-ml-train's
results document shows it; see section 25 for where each stands.

## 25. As built: differences and first results

**Not built, or built differently:**

| Designed | As built |
|---|---|
| Separate fault variables (`INJECT_CONSUMER_DELAY_MS`, `GRPC_INJECT_DELAY_MS`) | one switch, `LAB_FAULT=<scenario>:<intensity>` (section 15) |
| About 15 mutants, nightly | 18 mutants (12 gRPC, 6 consumer), lab-mutation on demand |
| lab-ml-train retrains | models are refitted in every build; lab-ml-train evaluates, writes the model cards and the review list |
| Xray "ML insights" section | a comment on the Test Execution |
| Drift check (population stability index) | not built: change points show lasting shifts, a person adds the reset point |
| Host CPU load as a feature | not recorded; free memory only |
| Change-aware test order (UC6) | not built; order by new mutants per second |
| UC7 early warning at halfway | not built |
| Logs scanned for secrets before storage | no automated scan; the services mask secrets, templates mask numbers and IDs |
| Model files stored with SHA-256 | none stored (refitted each run); the check is in place for when one is |

**Added beyond the design:** service-log capture in `run.ps1`; the ML insights HTML page; lab-chaos builds judged
against lab-all's normal builds (`ML_BASELINE_JOB`); proposed timeouts compared with the current ones read from
the libraries.

**First results** (lab-all builds 12 to 21 rebuilt from their evidence, the two-mutant check, and the first
Jenkins build with stage 3, lab-all #23, on 27 Dec 2026):

| Use case | Result | Status |
|---|---|---|
| UC1 Build health | #23: "collecting: 2 of 5 comparable builds" (builds 20 and 22 at Pabot 4) | waits for 5 comparable builds, then the chaos benchmark |
| UC2 Change points | found the one reset point in `baselines.csv` (build 18) by itself | 1 of 1 |
| UC3 Root cause | no labelled build yet | waits for lab-chaos |
| UC4 Flaky tests | #23: 3 tests (Kafka TC004 and TC007 failing, TC022 flaky) | working |
| UC5 Redundant tests | average precision 0.134 against chance 0.125 on the 8 removed tests | target missed: text alone does not find them; the mutation fingerprint is the next signal |
| UC6 Test value | 2-mutant check: 1 killed, `c03-salary-boundary` survived (no test sends a salary of exactly 70000) | waits for the full lab-mutation run |
| UC7 Run time | builds 12 to 21: 80% interval held 83% of 224 test times; median error 62% against 50% for "same as last build" | too few comparable builds to claim |
| UC8 Failure triage | #23: Kafka TC004 and TC007 grouped as one new kind of failure | no labelled failures yet |
| UC9 Coverage | no test receives INVALID_ARGUMENT or ALREADY_EXISTS; no test produces `unknown-key`; no denial test for `metrics` | working |
