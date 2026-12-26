# gRPC service: quick start

Run the gRPC service tests in two steps. Everything is run from the **repository root**. Details are in
[README.md](README.md).

**You need:** Windows and Python 3.13. Docker is not needed for this suite.

## 1. Set up (once)

```powershell
.\run.ps1 setup
```

This creates `.venv`, installs the requirements and generates the gRPC code from `protos\employee.proto`.
(If PowerShell scripts are blocked on your computer, use `run.cmd` in place of `.\run.ps1` everywhere.)

## 2. Run the tests

```powershell
.\run.ps1 test grpc
```

This makes the lab certificates if needed, starts the gRPC server on port 50051 (mutual TLS), runs the 18 tests
and stops the server again.

Only the smoke tests, or a single test:

```powershell
.\run.ps1 test grpc --include smoke
.\run.ps1 test grpc --test "TC013*"
```

## Look at the results

- Robot report: `results\grpc\report.html`
- Server output: `results\grpc-server.log`

## Try the service by hand

```powershell
.\run.ps1 grpc-server                                           # window 1: the server (Ctrl+C stops it)
.\.venv\Scripts\python.exe grpc-service\client\example_client.py   # window 2: calls each RPC
```

## If something fails

| Symptom | Try |
|---|---|
| "Port 50051 is already in use" | stop the server left running in another window (Ctrl+C), then run again |
| "gRPC server did not start" | read `results\grpc-server.log` |
| "No module named 'employee_pb2'" | `.\run.ps1 setup` |
