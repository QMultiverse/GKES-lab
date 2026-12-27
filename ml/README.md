# Machine learning on the lab's builds

Stage 3 of the lab: models trained on the lab's own build evidence. Design, use cases and evaluation:
[docs/design/stage-3-machine-learning.md](../docs/design/stage-3-machine-learning.md). Everything here is
**advisory**: it explains builds and suggests work, and never changes a build's result.

## What it does (phases 3a to 3f)

| Use case | Module | Switches on |
|---|---|---|
| UC1 build health: is this build normal, and why not? Robust median and spread per feature and per test; a flag needs both a robust z-score of 3.5 and a real difference (e.g. 2 s and 1.5x for a test) | `health.py` | 5 comparable builds |
| UC1 layers 2 and 3: an Isolation Forest over all the build's figures at once, its score made a p-value by leave-one-out conformal calibration (alarm at 5%) | `forest.py` | 20 comparable builds |
| UC2 regression timeline: Bayesian online change-point detection over every test time, wait and service figure; the commits between, those touching the series' component first | `changepoint.py` | 6 builds |
| UC3 root cause: personalised PageRank over the dependency graph (tests, gRPC, Kafka, consumer, Elasticsearch, host), against the baseline "the component whose figure moved most" | `rootcause.py` | an unusual build |
| UC4 flaky tests: failure rate with a 90% credible interval (Beta-Binomial); broken, flaky, failed once, near-flaky | `flaky.py` | the first build |
| UC7 run time: each test's 80% range (gradient-boosted quantile regression, conformally calibrated on the newest builds); Pabot simulated for 1, 2, 4 and 8 processes; a proposed timeout per wait keyword | `runtime.py` | 6 comparable builds (the schedule and timeouts at once) |
| UC8 triage: failures matched to earlier ones (normalised text, TF-IDF, clusters) with the component their labelled builds point at; new and surging log templates (Drain) | `triage.py` | the first failure; logs from the first build that saves them |
| UC9 coverage and traceability: RPCs never called, status codes never seen, dead-letter reasons never produced, Kafka principals without a denial test, Robot tests without an Xray key, Xray Tests without a Robot test | `gaps.py` | the first build |
| UC5 redundant tests by what they do: the kill matrix of a mutation run; tests with the same fingerprint (the mutants they kill); text pairs cleared or confirmed by behaviour; set cover | `mutation.py` | a mutation run |
| UC6 test value and order: mutants killed and killed only by this test; most new mutants per second first, scored by APFD against today's order and random | `mutation.py` | a mutation run |
| UC5 redundant tests by what they say: TF-IDF of each test's name, documentation, tags, keywords and arguments (read with Robot's parser, one level into the lab's keywords); cosine similarity; which test of a pair is narrower; clusters | `redundancy.py` | always (no build data needed) |

**Comparable builds** (`features.py`): the same job and `PARALLEL_TESTS`, after the same reset point in
`baselines.csv`, with no fault or mutant switched on and no incident label in `labels.csv`.

## Commands

```powershell
.venv\Scripts\python.exe -m ml status   --history <folder>      # builds per comparison group; what is on
.venv\Scripts\python.exe -m ml insights --history <folder>      # ML's view of the latest build
.venv\Scripts\python.exe -m ml insights 21 --history <folder>   # ... of build 21
.venv\Scripts\python.exe -m ml insights all --history <folder>  # ... of your last local "all" run
.venv\Scripts\python.exe -m ml gaps     --history <folder> --xray
.venv\Scripts\python.exe -m ml redundant                        # candidate pairs among today's tests
.venv\Scripts\python.exe -m ml redundant --at 3c6e83e^ --score  # the evaluation below
.\run.ps1 mutation                                               # every suite with no mutant, then per mutant
.\run.ps1 mutation g01-search-ignores-department,c03-salary-boundary   # just these
.venv\Scripts\python.exe -m ml mutation --results results\mutation  # the kill matrix again
.venv\Scripts\python.exe -m ml review   --history <folder>      # the review list (--csv FILE: reviews.csv rows)
.venv\Scripts\python.exe -m ml evaluate --history <folder> --out results\ml-evaluation.md
.venv\Scripts\python.exe -m ml share results\all\ml-insights.json --html results\all\ml-insights.html
```

`<folder>` holds downloaded evidence zips (S3 → `evidence/lab-all/...`) or folders with a `telemetry.json`.
`--xray` reads the project's Xray Tests to compare them with the Robot tests; it writes nothing. Locally, nothing
is written to S3 or Xray.

In Jenkins, `--history s3` reads the dataset kept below `ml/datasets/<job>/`, adds the builds whose evidence
arrived since, and writes a new snapshot named by its SHA-256 (`--save` also keeps the insights and model cards).

## UC5 by text: the evaluation, as it came out

The 64 tests before the review in commit 3c6e83e, ranked by each method, scored against the 8 tests the review
removed. The rankings and the target (6 of 8 found at 50% precision) were set before the experiment and not tuned
on the answer.

| Ranking | Average precision | Found in the top 8 | Target |
|---|---|---|---|
| directional (similarity, the narrower test of a pair) | 0.13 | 0 of 8 | not met |
| similarity alone | 0.13 | 0 of 8 | not met |
| name overlap (baseline) | 0.10 | 0 of 8 | not met |
| chance | 0.125 | 1 of 8 | |

Why:
- **Data-driven variants look alike.** The top of every ranking is the security tests that run one keyword with
  different cases (unsigned, tampered, other-secret messages; a certificate from another CA or for another
  name). Their text is alike; their behaviour is meant to differ.
- **A plausible partner, too low.** For 4 of the 8 the nearest test is a plausible overlap: SCRUM-27 (search
  several departments) and SCRUM-26 (search one), SCRUM-43 and SCRUM-44 (two ingestion tests, both removed),
  SCRUM-60 (produce several events) and SCRUM-65 (offset tracking), at 0.41 to 0.48: below the variants.
- **Not in the words.** SCRUM-61 tested Logstash, which the Java consumer had replaced. SCRUM-58, SCRUM-70 and
  SCRUM-33 are at most 0.34 alike to any test: whatever made them redundant is not in what they say. (The commit
  does not record each test's reason; `reviews.csv` can, for the next review.)

So text alone is not evidence of redundancy here. Phase 3d adds what the tests *do* (the mutation kill matrix):
tests that catch the same mutants are redundant in behaviour, whatever their words. Today's candidates
(`ml redundant`) are all such variants; a person marks the ones to keep in `reviews.csv` (decision `keep`, with
the partner), and they are not proposed again.

## The chaos benchmark (phase 3c)

`LAB_FAULT=<scenario>:<intensity>` switches one fault on (`chaos/__init__.py`; `python -m chaos list`):

| Fault | Component | Intensities |
|---|---|---|
| `consumer-slow`: the consumer waits this long before each bulk write | consumer | 200, 1000 ms |
| `grpc-slow`: the gRPC server waits this long on each call | grpc | 50, 300 ms |
| `es-pause`: docker pause lab-elasticsearch, 30 s into the tests, for this long | elasticsearch | 10, 30 s |
| `es-starved`: docker update --cpus: Elasticsearch gets this many CPUs for the run | elasticsearch | 0.5, 0.25 CPUs |
| `kafka-pause`: docker pause lab-kafka, 30 s into the tests, for this long | kafka | 5, 15 s |
| `dead-letter-flood`: this many unsigned and expired messages, sent as the tests start | consumer | 50, 500 messages |
| `host-memory`: a helper process holds this much memory for the run (always leaving 1.5 GB free) | host | 4, 8 GB |

The gRPC server and the consumer read `LAB_FAULT` for the delays (and log a warning); run.ps1 applies the rest
around the tests (`python -m chaos before | during | after`) and undoes it at `services-stop` and `down`. The fault
is recorded in telemetry (`build.fault_injection`), so these builds are never a baseline and their component is
the known answer for scoring UC1 (detection) and UC3 (top-1, top-3). The `lab-chaos` job runs them
(jenkins/README.md); locally: `$env:LAB_FAULT = "es-pause:30"; .\run.ps1 test all --parallel 4`.

So far: on the real lab-all history, UC2 found by itself the shift the reset point in `baselines.csv` marks (Kafka
test times from build 18, suspect commit 3c6e83e, which touched the tests). UC1 layers 2 and 3 and UC3 wait for
20 builds and the chaos builds; on synthetic builds PageRank put the host first where the baseline picked the
consumer, which is the case it exists for. That is not evidence yet: the chaos benchmark is.

## Run time and triage (phase 3e)

- **Run time (UC7).** On lab-all builds 12 to 21 (rolling origin, each build predicted from the ones before):
  the 80% range held 83% of 224 test times (target 75 to 85%); the median error was 62%, worse than "the same
  as last build" (50%), because those builds span the build 18 change. Within one comparison group it should do
  better: the evaluation in 3f runs per group.
- **Timeouts.** Proposed at 3 times the slowest delivery seen; e.g. "Wait For Dead Letter Message": slowest 14.6 s
  against today's 60 s timeout. A person decides.
- **Logs.** run.ps1 saves the gRPC server's and the consumer's logs of each run to `results\<suite>\logs\` (the
  evidence zip keeps them, after its secret scan); telemetry keeps their Drain templates with counts
  (`build.log_templates`), and triage flags templates that are new or far more frequent than usual.

## Sharing, review and evaluation (phase 3f)

| Who | Where | What |
|---|---|---|
| Engineers | the Jenkins build | headline in the description; `ml-insights.html` and `.json` archived |
| QA leads | the Xray Test Execution | an **ML insights** comment: headline, every use case, model versions, link to the page |
| Trends | Grafana **ML Insights** | verdict, anomaly score and p-value, changes, run time per Pabot setting, flaky rates, likely cause (`lab_ml_*`, `ml/share.py`) |
| Test owners | the review list | flaky, redundant and low-value tests, survived mutants, timeouts far above what deliveries take, coverage gaps |
| Auditors | S3 `ml/insights/`, `ml/evaluations/`, `ml/models/` | each conclusion with its model, data snapshot and evidence zip; model cards with their scores |

- `python -m ml review --history H [--mutation FILE] [--csv FILE]`: the review list. Decide each row (keep,
  merge, remove, fix, apply) and copy it into `ml/reviews.csv`; a decided row is never proposed again, and a
  removal is ground truth for UC5. Nothing is changed automatically. Tests that kill no mutant are listed only
  after a run of at least 10 mutants; the current timeouts are read from the libraries' `wait_for_*` defaults.
- `python -m ml evaluate --history H [--baseline H2] [--mutation FILE] [--out FILE]`: every use case scored,
  with its counts, as a results document. Nothing is claimed from fewer than 5 cases. lab-ml-train runs it weekly
  and after lab-chaos and lab-mutation (jenkins/README.md).
- `python -m ml share FILE --html OUT [--push]`: an insights file as the page and as Grafana gauges (Pushgateway,
  group `source="ml"`, so the build's telemetry is never replaced).

First results document (lab-all builds 12 to 21 and the two-mutant check, 26 Dec 2026): UC2 found the one reset
point in `baselines.csv` (build 18); UC1, UC3 and UC8 have no labelled build to score yet (they wait for the
chaos builds); UC5 as above; UC6 and UC7 too few to claim. That is the honest state until the collection
schedule, lab-chaos and lab-mutation have run.

## Mutants (phase 3d)

`mutation/mutants.json` lists 18 deliberate bugs: 12 in the gRPC server (`grpc-service/server/mutants.py`) and 6
in the Java consumer (`Mutants.java`), such as "search ignores the department", "a missing employee answers
INTERNAL", "salary_category is high from 70000 itself", "the consumer accepts messages of any age". Each is off
unless `LAB_MUTANT` names it exactly; the server and the consumer log a warning when one is on; unit tests prove
each changes only what it says. Never set `LAB_MUTANT` outside a mutation run.

`.\run.ps1 mutation` (and the `lab-mutation` job) runs all suites once with no mutant, then once per mutant, 4
tests at a time, keeps each run's `output.xml` in `results\mutation\<mutant>\`, and prints the kill matrix:

- **Mutation score** and **survivors**: bugs no test notices, each one an idea for a test.
- **Same behaviour**: tests that kill the same mutants. With the text candidates: *strong* when words and
  behaviour agree, *cleared* when they are alike in words only (e.g. the security variants).
- **Set cover**: the fewest tests, cheapest first, that still kill every killed mutant, with their seconds.
- **Order (UC6)**: most new mutants per second first, scored by APFD against today's order and random orders;
  each mutant is left out of the order it is scored on, so the score is not learned from the answer.

First check (baseline and two mutants, run locally): g01 "search ignores the department" was killed by one
test only, SCRUM-26; c03 "salary_category is high from 70000 itself" **survived**: the Java unit tests check the
boundary, but no Robot test sends a salary of exactly 70000.

Limits: 18 mutants are a small sample of possible bugs; a test that kills none may test what no mutant touches
(Elasticsearch's own behaviour, for example: the lab has no mutants in Elasticsearch).

## The files people edit

| File | What it says | Example |
|---|---|---|
| `baselines.csv` | from this build on, earlier builds are not comparable | lab-all 18: the Kafka tests moved to the Java client |
| `labels.csv` | what really happened in a build, and which component | lab-all 21: the PC had just woken from standby |
| `reviews.csv` | people's decisions on ML's candidates: the ground truth for evaluation | the 8 tests removed in commit 3c6e83e |

## Data and governance

- `ml/datasets/<job>/<sha256>.json`: an immutable snapshot of every build's telemetry, with the evidence zip's
  SHA-256 and the previous snapshot (`parent`); `latest.json` points at the newest. A snapshot whose content does
  not match its name is refused.
- `ml/models/<model>/<version>/model-card.json`: purpose, data snapshot, features, settings, evaluation, limits
  and the code commit.
- `ml/insights/<job>/<build>.json`: a build's insights with their lineage (dataset, evidence, models, code).
- Kept 730 days (`MlRetentionDays` in `infra/evidence-bucket.yaml`); Jenkins' key may add and read below `ml/`
  but never delete. `ml/store.py` refuses to write anywhere else.

## Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s ml\tests -t .
```
