# gRPC employee service

A small gRPC service for employees (create, read, update, delete, search, streaming) and the Robot Framework
tests for it. The service can also publish every change to Kafka, which is what the end-to-end suite tests.
For the shortest path to a green run, see [QUICK_START.md](QUICK_START.md).

```
grpc-service/
├── protos/employee.proto            the service definition
├── generated/                       Python code generated from the proto (not in git: see below)
├── server/employee_server.py        the service, with 5 employees in memory
├── server/kafka_publisher.py        optional: publishes create/update/delete events to Kafka
├── client/employee_client.py        a plain Python client
├── client/example_client.py         a runnable example using that client
├── client/GrpcEmployeeLibrary.py    the Robot Framework library
├── keywords/grpc.robot              reusable keywords
└── tests/grpc_employee_tests.robot  18 test cases (5 of them security tests)
```

The service is secured with **mutual TLS (mTLS)**: see [Security](#security-mutual-tls).

## Running

From the repository root (Windows, Python 3.13; no Docker needed for this suite):

```powershell
.\run.ps1 setup                         # once: .venv, requirements, generated gRPC code, certificates
.\run.ps1 test grpc                     # starts the server, runs the suite, stops the server
.\run.ps1 test grpc --include smoke     # any robot options after the suite name
```

The report is written to `results\grpc\report.html`, and the server's output to `results\grpc-server.log`.
In Jenkins this suite is the `jenkins/Jenkinsfile.grpc` pipeline, which also publishes the results to Xray
(Test Set *gRPC service*).

To run the server on its own, for trying it out by hand:

```powershell
.\run.ps1 grpc-server            # in this window; Ctrl+C stops it
.\run.ps1 grpc-server -Kafka     # also publish events to Kafka (start it first: .\run.ps1 up kafka)
```

## The generated code

`generated/employee_pb2.py` and `generated/employee_pb2_grpc.py` are created from `protos/employee.proto` by
`.\run.ps1 setup`. They are created again before every gRPC or end-to-end run if the proto is newer. They are
not in git, so they can never be out of step with the proto. After changing the proto, just run the tests.

## The service

| RPC | Request → response | |
|---|---|---|
| `GetEmployee` | `EmployeeRequest` (id) → `EmployeeResponse` | `NOT_FOUND` if there is no such id |
| `GetAllEmployees` | `EmptyRequest` → `EmployeeListResponse` | |
| `CreateEmployee` | `CreateEmployeeRequest` → `EmployeeResponse` | |
| `UpdateEmployee` | `UpdateEmployeeRequest` → `EmployeeResponse` | `NOT_FOUND` if there is no such id |
| `DeleteEmployee` | `EmployeeRequest` → `DeleteResponse` | |
| `SearchByDepartment` | `DepartmentRequest` → `EmployeeListResponse` | exact department name |
| `StreamEmployees` | `EmptyRequest` → stream of `EmployeeResponse` | server streaming |

The server listens on port **50051** (`GRPC_PORT` changes it; the tests use `${GRPC_PORT}` in
`keywords/grpc.robot`). It starts with these employees, kept in memory only, so a restart resets them:

| ID | Name | Department | Age | Salary |
|---|---|---|---|---|
| 1 | John Doe | Engineering | 30 | 75,000 |
| 2 | Jane Smith | Marketing | 28 | 65,000 |
| 3 | Bob Johnson | Sales | 35 | 70,000 |
| 4 | Alice Williams | Engineering | 32 | 80,000 |
| 5 | Charlie Brown | HR | 29 | 60,000 |

## Security: mutual TLS

The server has **no plain-text port**: every connection is TLS, and both sides show a certificate.

- **The server** shows `certs/grpc-server.crt` (valid for `localhost`, `127.0.0.1` and `::1`) and accepts only
  clients whose certificate is signed by the lab CA (`require_client_auth=True`).
- **The client** (`client/employee_client.py`, used by the Robot library and the end-to-end suite) checks the
  server's certificate against the lab CA and its name, and shows its own certificate, `certs/robot-tests.crt`.

The certificates are made by `.\run.ps1 certs` (`security/make_certs.py`): a lab certificate authority (CA)
and, signed by it, a certificate for each server and client, in PEM format. They go into `certs/`, which is
git-ignored: never commit it. `run.ps1` makes them when they are missing or close to expiry, so you rarely need
the command; `.\run.ps1 certs renew` makes new ones. Jenkins makes fresh ones in every build. `LAB_CERT_DIR`
points the server and client to another folder.

In code, the client side is:

```python
creds = grpc.ssl_channel_credentials(root_certificates=ca, private_key=client_key, certificate_chain=client_cert)
channel = grpc.secure_channel("localhost:50051", creds)
```

and the server side:

```python
creds = grpc.ssl_server_credentials([(server_key, server_cert)], root_certificates=ca, require_client_auth=True)
server.add_secure_port("[::]:50051", creds)
```

TC016-TC020 show that the server and client refuse what they should (keyword `GRPC Connection Should Be
Refused`, which opens a separate connection and expects `UNAVAILABLE`):

| Test | Connection | Refused by |
|---|---|---|
| TC016 | plain text, no TLS | server |
| TC017 | TLS, but no client certificate | server |
| TC018 | a client certificate from another CA (`certs/untrusted/`) | server |
| TC019 | a server certificate the client's CA did not sign | client |
| TC020 | the server's certificate checked for another name | client |

### Publishing to Kafka

When `KAFKA_BOOTSTRAP_SERVERS` is set (`.\run.ps1 grpc-server -Kafka` sets it to `localhost:9092`), every
create, update and delete is published as JSON to the `grpc-employee-events` topic (`KAFKA_EMPLOYEE_TOPIC`
changes it). The event carries `event_type` (`employee_created`, `employee_updated` or `employee_deleted`)
and the employee's fields. The Java consumer (kafka-pipeline/consumer-java) indexes the events in `kafka-messages-grpc-employee-events-<date>`.

Kafka is secured: the publisher connects with TLS and the service's own client certificate
(`certs/grpc-service.crt`), which Kafka allows to write this topic only, and signs every event with HMAC
(`security/clients.py`; the secret is `kafka_hmac_key` in the lab secrets file), as the Java consumer requires.
See [kafka-pipeline/README.md](../kafka-pipeline/README.md#security).

Publishing never makes a gRPC call fail: if Kafka is not set or cannot be reached, the service works exactly
as without it and logs a warning.

The server handles requests on several threads: all reads and changes of the employees go through one lock,
and listing and streaming work on a copy, so parallel requests can never get the same id or break a stream.

## Metrics

Every call is counted and timed for Prometheus by a server interceptor (`server/grpc_metrics.py`): calls by
method and status code, handling time, messages sent, calls in flight, and the employee events sent to Kafka.
They are served on http://127.0.0.1:9464/metrics (this PC only; `GRPC_METRICS_PORT`, 0 turns them off), where the
observability stack collects them ([observability/README.md](../observability/README.md)). No employee data is
ever part of a metric. Unit tests: `.venv\Scripts\python.exe -m unittest discover -s grpc-service\tests`.

## Running tests in parallel

Tests are independent of each other, so `.\run.ps1 test grpc --parallel 4` runs them in 4 processes with
Pabot. In Jenkins the `PARALLEL_TESTS` parameter sets the number (default 1). On this small suite it is not
much faster: each process has to start Robot and connect first.

## Test cases

| Test | Tags | What it checks |
|---|---|---|
| TC001 | smoke, connection | the server is reachable |
| TC002 | retrieval, smoke | get one employee by id |
| TC003 | retrieval, list | get all employees, each with the required fields |
| TC004 | creation, modification | create an employee |
| TC005 | modification, update | update an employee |
| TC006 | deletion, modification | delete an employee |
| TC007 | search, query | search one department |
| TC009 | streaming, advanced | server streaming returns every employee |
| TC010 | validation, data-integrity | field values and types |
| TC011 | error-handling, negative | a missing employee is reported as an error |
| TC012 | creation, batch | create several employees |
| TC013 | e2e, crud | create, read, update and delete in one flow |
| TC015 | repeated | many lookups in a row, by id and in three departments |
| TC016-TC020 | security, tls / mtls | connections without TLS or with the wrong certificates are refused |

## Keywords

From the library (`client/GrpcEmployeeLibrary.py`): `Connect To GRPC Server`, `Disconnect From GRPC Server`,
`Get Employee By ID`, `Get All Employees`, `Create Employee`, `Update Employee`, `Delete Employee`,
`Search Employees By Department`, `Stream All Employees`, `Get Employee Count`, `Employee Should Have Field`,
`Employees List Should Have Count`, `GRPC Connection Should Be Refused`.

From `keywords/grpc.robot`: `Setup GRPC Connection`, `Teardown GRPC Connection`, `Verify Employee Exists`,
`Verify Employee Has Name`, `Verify Employee Has Department`, `Create Test Employee`,
`Search And Verify Department`, `Verify All Employees Have Same Department`, `Get Employee Field Value`,
`Wait For Employee Count`, `Verify Employee Count`.

## Calling the service from Python

With the server running (`.\run.ps1 grpc-server`), from the repository root:

```powershell
.\.venv\Scripts\python.exe grpc-service\client\example_client.py
```

Or in your own script:

```python
import sys
sys.path.insert(0, "grpc-service/client")
from employee_client import EmployeeClient

client = EmployeeClient(host="localhost", port=50051)   # mTLS with the lab certificates in certs/
print(client.get_employee(1).name)
print(client.search_by_department("Engineering").total_count)
created = client.create_employee("Test User", "test@company.com", "IT", 30, 70000)
print(created.id)
client.close()
```

## Adding an RPC

1. Add it to `protos/employee.proto`.
2. Implement it in `server/employee_server.py` (the generated code is refreshed on the next run).
3. Add a method to `client/employee_client.py` and a keyword to `client/GrpcEmployeeLibrary.py`.
4. Write tests in `tests/grpc_employee_tests.robot`.

## Troubleshooting

**"Port 50051 is already in use".** A server from an earlier run is still running. Stop it with Ctrl+C in its
window, or find it with `netstat -ano | findstr :50051` and stop that process with `taskkill /PID <pid> /F`.

**"gRPC server did not start".** Look at `results\grpc-server.log`.

**"No module named 'employee_pb2'".** The generated code is missing: run `.\run.ps1 setup`.

**"Certificate files missing"** or **"CA certificate not found".** Make the certificates: `.\run.ps1 certs`.

**"failed to connect to all addresses ... Tls handshake failed"** or **"End of TCP stream".** The TLS
handshake failed: a client without the lab certificates, or certificates from different runs of
`run.ps1 certs`. Restart the server after `.\run.ps1 certs renew`, so both sides use the same CA.

**"failed to connect to all addresses"** when running the tests by hand. The server isn't running: start it
with `.\run.ps1 grpc-server`, or use `.\run.ps1 test grpc`, which starts it for you.
