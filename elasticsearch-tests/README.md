# Elasticsearch tests

Robot Framework tests for working with Elasticsearch from Python: loading data from pandas DataFrames and CSV
files, reading it back, querying, and checking that nothing is lost on the way.

```
elasticsearch-tests/
├── libraries/ElasticsearchLibrary.py   connect, ingest (CSV, DataFrame), retrieve, query, DataFrame checks
├── keywords/es.robot                   reusable keywords
├── resources/sample_employees.csv      10 sample employees
└── tests/elasticsearch_tests.robot     10 test cases
```

## Running

From the repository root (Windows, Docker Desktop, Python 3.13):

```powershell
.\run.ps1 setup                       # once: .venv, requirements
.\run.ps1 test es                     # starts Elasticsearch if needed, then runs the suite
.\run.ps1 test es --include smoke     # any robot options after the suite name
```

`.\run.ps1 test es` starts only the `es` Docker group: Elasticsearch 8.17 on http://localhost:9200, single
node, security off, from the root `docker-compose.yml`. The report is written to `results\es\report.html`.
In Jenkins this suite is the `jenkins/Jenkinsfile.es` pipeline, which also publishes the results to Xray
(Test Set *Elasticsearch*).

When you're done: `.\run.ps1 down` stops the containers (data kept), and `.\run.ps1 clean` also deletes
the data.

## Test data

Each test works in **its own index**, `test-employee-index-<test>` (e.g. `test-employee-index-tc003`, set as
`${TEST_INDEX}` by the suite's Test Setup `Use Own Test Index`), and deletes it afterwards. So tests never touch
each other's data and can run in parallel. Two data sources:
- `resources/sample_employees.csv`: 10 employees with `name, age, email, department, salary, hire_date`
- a 5-row sample DataFrame built in the library (`Create Sample Dataframe`)

To use your own data, put a CSV in `resources/` and point `${CSV_FILE}` in the suite at it.

## Test cases

| Test | Tags | What it checks |
|---|---|---|
| TC001 | smoke, connection | Elasticsearch is reachable |
| TC002 | ingestion, dataframe | a DataFrame is indexed in full |
| TC003 | ingestion, csv | a CSV file is indexed in full |
| TC004 | retrieval, validation | records come back with the expected columns |
| TC005 | query, search | records can be queried by department |
| TC006 | validation, integrity | the values read back match what was indexed |
| TC007 | dataframe, columns | column values in the retrieved DataFrame |
| TC008 | utility, validation | index existence checks |
| TC009 | e2e, comprehensive | ingest, retrieve, query and check in one flow |
| TC010 | performance, stress | several ingestions in a row |

## Keywords

From the library (`libraries/ElasticsearchLibrary.py`): `Connect To Elasticsearch`,
`Disconnect From Elasticsearch`, `Ingest Data From CSV`, `Ingest Data From Dataframe`, `Retrieve All Records`,
`Retrieve Records With Query`, `Get Document Count`, `Delete Index`, `Index Exists`, `Create Sample Dataframe`,
`Dataframe Should Contain Rows`, `Dataframe Should Contain Column`, `Get Dataframe Column Values`.
Retrieved records come back as pandas DataFrames.

From `keywords/es.robot`: `Setup Elasticsearch Connection`, `Teardown Elasticsearch Connection`,
`Create Test Index With Sample Data`, `Ingest CSV Data Into Index`, `Verify Index Contains Expected Records`,
`Retrieve And Validate Data`, `Search Records By Department`, `Cleanup Test Index`,
`Verify DataFrame Structure`, `Get All Unique Values From Column`, `Wait For Index To Be Ready`.

The connection settings are `${ES_HOST}` (localhost) and `${ES_PORT}` (9200) in `keywords/es.robot`. The
Python client's major version must match the server's (8.x): see `requirements.txt`.

## Running tests in parallel

Tests are independent of each other, so `.\run.ps1 test es --parallel 4` runs them in 4 processes with
Pabot. In Jenkins the `PARALLEL_TESTS` parameter sets the number (default 1). On this small suite it is not
much faster: each process has to start Robot and connect first.

## Looking at the data

```powershell
curl.exe "http://localhost:9200/_cat/indices?v"
curl.exe "http://localhost:9200/test-employee-index-*/_search?pretty&size=5"   # only while a test runs
```

For Kibana (http://localhost:5601), start everything with `.\run.ps1 up all`.

## Troubleshooting

**Connection refused.** Elasticsearch isn't running or isn't ready yet: `.\run.ps1 status` shows its health,
and `.\run.ps1 logs elasticsearch` shows why it didn't start. If it runs out of memory, raise `ES_JAVA_OPTS`
in `docker-compose.yml`.

**Counts are off right after indexing.** Elasticsearch makes new documents searchable after a refresh. The
library refreshes the index after ingesting, so check for a test that indexes without the library's keywords.

**Old data gets in the way.** `.\run.ps1 clean`, then run the tests again.
