# Kafka pipeline: quick start

Run the Kafka → Java consumer → Elasticsearch tests in three steps. Everything is run from the **repository root**.
Details are in [README.md](README.md).

**You need:** Windows with Docker Desktop running, and Python 3.13.

## 1. Set up (once)

```powershell
.\run.ps1 setup
```

This creates `.venv` and installs the requirements. (If PowerShell scripts are blocked on your computer, use
`run.cmd` in place of `.\run.ps1` everywhere.)

## 2. Run the tests

```powershell
.\run.ps1 test kafka
```

This starts Kafka, the Java consumer and Elasticsearch from the root `docker-compose.yml`, waits until they are
healthy, and runs the 21 tests. The first time, Docker downloads the images, which takes a few minutes.

Only the smoke tests:

```powershell
.\run.ps1 test kafka --include smoke
```

## 3. Look at the results

- Robot report: `results\kafka\report.html`
- The indexed messages (Elasticsearch speaks HTTPS only and needs a user; this reads the robot-tests
  password from the secrets file without showing it):
  ```powershell
  curl.exe --ssl-no-revoke --cacert certs\ca.crt -u "robot-tests:$((Get-Content $env:USERPROFILE\.lab\secrets.json | ConvertFrom-Json).es_tests_password)" `
      "https://localhost:9200/kafka-messages-employee-events-*/_search?pretty&size=5"
  ```
- For Kibana (http://localhost:5601) and Kafka UI (http://localhost:8081), start everything with
  `.\run.ps1 up all`.

## When you're done

```powershell
.\run.ps1 down      # stop the containers, keep the data
.\run.ps1 clean     # or: stop them and delete the data
```

## If something fails

| Symptom | Try |
|---|---|
| A service is not healthy | `.\run.ps1 status`, then `.\run.ps1 logs <service>` |
| Messages don't reach Elasticsearch | `.\run.ps1 logs kafka-consumer`; the first messages can take a few seconds |
| A port is already in use | stop whatever uses 9092, 9200 or 9600, or change the port in `docker-compose.yml` |
| Old data gets in the way | `.\run.ps1 clean`, then run the tests again |
