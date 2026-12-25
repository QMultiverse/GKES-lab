# Elasticsearch tests

Robot Framework tests for working with Elasticsearch from Python: loading data from pandas DataFrames and CSV
files, reading it back, querying, and checking that nothing is lost on the way.

```
elasticsearch-tests/
├── libraries/ElasticsearchLibrary.py   connect, ingest (CSV, DataFrame), retrieve, query, DataFrame checks
├── keywords/es.robot                   reusable keywords
├── resources/sample_employees.csv      10 sample employees
└── tests/elasticsearch_tests.robot     16 test cases (6 of them security tests)
```

Elasticsearch is secured with **HTTPS and a username and password**: see [Security](#security).

## Running

From the repository root (Windows, Docker Desktop, Python 3.13):

```powershell
.\run.ps1 setup                       # once: .venv, requirements, certificates, lab passwords file
.\run.ps1 test es                     # starts Elasticsearch if needed, then runs the suite
.\run.ps1 test es --include smoke     # any robot options after the suite name
```

`.\run.ps1 test es` starts only the `es` Docker group: Elasticsearch 8.17 on https://localhost:9200, single
node, secured, from the root `docker-compose.yml`. The report is written to `results\es\report.html`.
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

## Security

Elasticsearch accepts only **HTTPS** (certificate `certs/elasticsearch.crt` from the lab CA, valid for
`elasticsearch` and `localhost`), and every request needs a **username and password**. A one-off `es-init`
container creates the users at start-up, each allowed only what it needs:

| User | Used by | Allowed |
|---|---|---|
| `elastic` | `es-init` and the Docker health check only | everything (built-in superuser) |
| `kafka-consumer` | the Java consumer | write `kafka-messages-*`, put its index template |
| `robot-tests` | these tests, the Kafka and end-to-end suites | everything on `test-employee-index*`; read `kafka-messages-*`; cluster health |

The passwords are random, made once by `.\run.ps1 secrets` into `%USERPROFILE%\.lab\secrets.json`, outside
the repository; Jenkins has a copy as the `lab-secrets` credential. `run.ps1` hands them to the containers and
the tests as environment variables: the tests read `ES_TESTS_PASSWORD`, never a Robot variable, so the password
is not in `output.xml`, the logs or the evidence sent to Xray. Start the stack through `run.ps1` (not with
`docker compose up` on its own), which also makes the certificates and recreates the containers when the
certificates are renewed.

The client side (`security/clients.py`):

```python
Elasticsearch("https://localhost:9200", ca_certs="certs/ca.crt", basic_auth=("robot-tests", password))
```

TC011-TC016 show what is refused (keyword `Elasticsearch Request Should Be Refused`, a separate connection):

| Test | Request | Result |
|---|---|---|
| TC011 | plain `http://` | connection closed |
| TC012 | no username and password | 401 |
| TC013 | wrong password | 401 |
| TC014 | server certificate checked against another CA | the client refuses the connection |
| TC015 | `robot-tests` writes to `kafka-messages-*` | 403 |
| TC016 | `robot-tests` deletes a `kafka-messages-*` index | 403 |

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
| TC011-TC016 | security, tls / authentication / authorization | plain HTTP, missing or wrong credentials, untrusted certificates and forbidden writes are refused |

## Keywords

From the library (`libraries/ElasticsearchLibrary.py`): `Connect To Elasticsearch`,
`Disconnect From Elasticsearch`, `Ingest Data From CSV`, `Ingest Data From Dataframe`, `Retrieve All Records`,
`Retrieve Records With Query`, `Get Document Count`, `Delete Index`, `Index Exists`, `Create Sample Dataframe`,
`Dataframe Should Contain Rows`, `Dataframe Should Contain Column`, `Get Dataframe Column Values`,
`Elasticsearch Request Should Be Refused`.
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
curl.exe --ssl-no-revoke --cacert certs\ca.crt -u "robot-tests:$((Get-Content $env:USERPROFILE\.lab\secrets.json | ConvertFrom-Json).es_tests_password)" `
    "https://localhost:9200/_cat/indices?v"
```

This reads the password from the secrets file without showing it. `--ssl-no-revoke`: Windows' curl would
otherwise try to check whether the certificate was revoked, which the lab CA does not publish. `robot-tests` sees only the test indexes and
`kafka-messages-*`.

Kibana (`.\run.ps1 up all`, http://localhost:5601) connects over HTTPS as the built-in `kibana_system` user
(`kibana_password` in the lab secrets file); log in to it in the browser as `elastic` (`elastic_password`).

## Troubleshooting

**Connection refused.** Elasticsearch isn't running or isn't ready yet: `.\run.ps1 status` shows its health,
and `.\run.ps1 logs elasticsearch` shows why it didn't start. If it runs out of memory, raise `ES_JAVA_OPTS`
in `docker-compose.yml`.

**Counts are off right after indexing.** Elasticsearch makes new documents searchable after a refresh. The
library refreshes the index after ingesting, so check for a test that indexes without the library's keywords.

**Old data gets in the way.** `.\run.ps1 clean`, then run the tests again.

**401 Unauthorized.** The passwords in the containers and in the secrets file differ, e.g. after editing the
file: `.\run.ps1 up es` sets them again (es-init runs on every start).

**403 Forbidden.** `robot-tests` may only use `test-employee-index*` (and read `kafka-messages-*`): give a new
test index a name starting with `test-employee-index`, or add the pattern to the `lab_tests` role in
`docker-compose.yml`.

**"ES_TESTS_PASSWORD is not set".** Run the tests through `run.ps1`, which reads the secrets file; make the
file with `.\run.ps1 secrets`.

**Certificate errors (TlsError).** The certificates were renewed while Elasticsearch kept the old ones:
`.\run.ps1 up es` recreates the containers when the certificates are newer.
