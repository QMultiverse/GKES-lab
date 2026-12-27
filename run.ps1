<#
  One entry point for the lab. Run from this folder:  .\run.ps1 <command> [options]
  (or run.cmd <command> if PowerShell scripts are blocked on this computer)

  setup                      create .venv, install requirements, gRPC code, certificates, lab passwords file
  certs [renew]              make the lab certificates in certs\ (kept while valid; renew: new ones)
  secrets                    make the lab passwords file, %USERPROFILE%\.lab\secrets.json (once; never printed)
  up <es|kafka|all>          start a Docker group and wait until it is healthy
  down                       stop all containers (data kept)
  clean                      stop all containers and delete their data
  status                     show containers and service health
  logs [service]             follow container logs (elasticsearch, kafka, kafka-consumer, ...)
  grpc-server [-Kafka]       run the gRPC server in this window (-Kafka: publish events to Kafka)
  test <suite> [robot args]  run one suite: grpc | es | kafka | e2e | all
                             e.g. .\run.ps1 test grpc --include smoke
                             --parallel N: the suite's tests in N processes (Pabot); e2e always in order.
                             test all --parallel N: the four suites at the same time, N processes each.
                             --no-start: use the services already started by "services"
                             Docker groups the suite needs are started for you.
  services [--skip <svc>]    start everything the suites need once (Docker, gRPC server in the background)
  services-stop              stop the background gRPC server started by "services"
  combine                    merge the suites' last results into results\all (report.html, log.html)
  health                     run the healthcheck tests of grpc, es and kafka; writes results\healthcheck.json
                             (lab-healthcheck job; $env:SIMULATE_UNHEALTHY = "grpc" etc. fakes an outage)
  xray-preview <suite|all>   show what Jenkins would publish to Xray for a suite's (or all) last results
                             (written to results\<suite>\xray-preview.json; nothing is uploaded)
  xray-tags <suite>          add the tests' Xray keys (e.g. SCRUM-20) as tags in the suite's .robot file
                             (reads Xray only; review with git diff, then commit)
  xray-create <suite>        create the suite's missing Xray tests from the .robot file, without running
                             them, and tag them (writes to Xray: shows the plan and asks first)
                             Only the Jenkins pipelines publish to Xray: see jenkins\README.md
  evidence-preview <suite|all>  show what Jenkins would upload to the S3 evidence bucket for a suite's (or all)
                             last results: one zip with telemetry, each file's SHA-256 (results\<suite>\evidence-preview.zip)
  evidence-verify <zip>      check an evidence zip downloaded from S3 against the manifest inside it (or a
                             folder holding manifest.json; see infra\README.md)
  telemetry <suite|zip|folder>  build a suite's telemetry from its last results (results\<suite>\telemetry.json),
                             or summarise the telemetry in a downloaded evidence zip or a folder of zips
  observability <up|down|status|check>  Prometheus, Pushgateway and Grafana (observability\README.md):
                             start (and leave running), stop, show the targets, or check the configuration
  ml <status|insights|gaps> --history <folder>  stage 3 machine learning on past builds (ml\README.md): e.g.
                             .\run.ps1 ml insights all --history <folder of evidence zips>; writes nothing to S3 or Xray
  mutation [all|id,id]       the suites once with no mutant, then once per mutant (mutation\mutants.json), 4 tests
                             at a time: results\mutation\<mutant>\output.xml and the kill matrix (about an hour)
#>
param(
    [Parameter(Position = 0)] [string] $Command = "help",
    [Parameter(Position = 1)] [string] $Target = "",
    [switch] $Kafka,
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $RobotArgs = @()
)

# "--parallel N" is for run.ps1 (Pabot), not for Robot: take it out of the Robot arguments
$Parallel = 1
$i = [array]::IndexOf([string[]]$RobotArgs, "--parallel")
if ($i -ge 0) {
    if ($i + 1 -ge $RobotArgs.Count -or $RobotArgs[$i + 1] -notmatch '^\d+$') { throw "--parallel needs a number, e.g. --parallel 4" }
    $Parallel = [int]$RobotArgs[$i + 1]
    $RobotArgs = @($RobotArgs | Select-Object -First $i) + @($RobotArgs | Select-Object -Skip ($i + 2))
}
# "--no-start" too: the services were started once by ".\run.ps1 services" (Jenkins' parallel test stages)
$NoStart = $RobotArgs -contains "--no-start"
$RobotArgs = @($RobotArgs | Where-Object { $_ -ne "--no-start" })

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Results = Join-Path $Root "results"
$GrpcPort = 50051
$GrpcPidFile = Join-Path $Results "grpc-server.pid"
$ChaosPidFile = Join-Path $Results "chaos.pid"
$RunStartedFile = Join-Path $Results "run-started.txt"
$env:PYTHONUTF8 = "1"

function Write-Step([string] $Text) { Write-Host "==> $Text" -ForegroundColor Cyan }

function Assert-Venv {
    if (-not (Test-Path $Py)) { throw "No .venv yet: run .\run.ps1 setup first." }
}

function Update-GrpcCode {
    $out = Join-Path $Root "grpc-service\generated"
    $proto = Join-Path $Root "grpc-service\protos\employee.proto"
    $pb2 = Join-Path $out "employee_pb2.py"
    if ((Test-Path $pb2) -and ((Get-Item $pb2).LastWriteTime -gt (Get-Item $proto).LastWriteTime)) { return }
    Write-Step "Generating gRPC code from protos\employee.proto"
    New-Item -ItemType Directory -Force $out | Out-Null
    & $Py -m grpc_tools.protoc -I grpc-service/protos --python_out=$out --grpc_python_out=$out employee.proto | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "gRPC code generation failed" }
    Set-Content -Path (Join-Path $out "__init__.py") -Value "" -Encoding ascii
}

# The lab certificates (security/make_certs.py): made when missing or close to expiry, kept otherwise
function Update-Certs([bool] $Renew = $false) {
    $certArgs = @("-m", "security.make_certs")
    if ($Renew) { $certArgs += "--renew" }
    & $Py @certArgs | ForEach-Object { if ($_ -like "*made*") { Write-Step $_ } else { Write-Host $_ } }
    if ($LASTEXITCODE -ne 0) { throw "Making the certificates failed" }
}

# The lab passwords and the Kafka signing secret (security/lab_secrets.py), from the secrets file outside the repository (LAB_SECRETS_FILE in
# Jenkins: the lab-secrets credential). They become environment variables of this script, so docker compose hands
# them to the containers and the Robot tests read them; they are never printed or written into the repository.
function Get-SecretsFile {
    if ($env:LAB_SECRETS_FILE) { return $env:LAB_SECRETS_FILE }
    return Join-Path $env:USERPROFILE ".lab\secrets.json"
}

function New-LabSecrets {
    & $Py -m security.lab_secrets create | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Making the lab secrets file failed" }
}

function Import-LabSecrets([bool] $Required = $false) {
    $file = Get-SecretsFile
    if (-not (Test-Path $file)) {
        if ($Required) { throw "No lab secrets file ($file): run .\run.ps1 secrets first." }
        return
    }
    $values = Get-Content $file -Raw -Encoding UTF8 | ConvertFrom-Json
    $names = [ordered]@{ ELASTIC_PASSWORD = "elastic_password"; ES_CONSUMER_PASSWORD = "es_consumer_password"
                         ES_TESTS_PASSWORD = "es_tests_password"; KIBANA_PASSWORD = "kibana_password"
                         KAFKA_HMAC_SECRET = "kafka_hmac_key"; ES_METRICS_PASSWORD = "es_metrics_password"
                         GRAFANA_ADMIN_PASSWORD = "grafana_admin_password" }
    # Observability's (stage 2) are optional: a secrets file from before them (e.g. Jenkins' lab-secrets) still
    # works; without es_metrics_password the Elasticsearch exporter is simply not allowed in
    $optional = @("ES_METRICS_PASSWORD", "GRAFANA_ADMIN_PASSWORD")
    foreach ($name in $names.Keys) {
        $value = $values.($names[$name])
        if ($value) { Set-Item -Path "Env:$name" -Value $value }
        elseif ($Required -and $name -notin $optional) {
            throw "$($names[$name]) is missing from $($file): run .\run.ps1 secrets to add it."
        }
    }
}

# Containers created before the current certificates still serve the old ones: recreate them
function Get-StaleCertsArgs {
    $ca = Join-Path $Root "certs\ca.crt"
    # Elasticsearch and Kafka serve certificates. No container yet: nothing to recreate (docker inspect would
    # fail, and its error stop this script)
    foreach ($id in @(docker ps -aq --filter "name=^lab-(elasticsearch|kafka)$")) {
        $created = docker inspect -f "{{.Created}}" $id
        if ((Get-Item $ca).LastWriteTimeUtc -gt ([datetime]::Parse($created)).ToUniversalTime()) {
            Write-Step "The certificates are newer than the containers: recreating them"
            return @("--force-recreate")
        }
    }
    return @()
}

function Test-Port([int] $Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try { return $client.ConnectAsync("localhost", $Port).Wait(500) } catch { return $false } finally { $client.Dispose() }
}

# The Docker network the lab's metrics endpoints and the observability stack (observability/) share. Created once
# and owned by neither project, so stopping the lab never disturbs Prometheus
function Initialize-ObservabilityNetwork {
    # ls, not inspect: inspect writes an error for a missing network, which PowerShell 5.1 turns into a failure
    if (-not (docker network ls -q --filter "name=^lab-observability$")) {
        docker network create lab-observability | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "Could not create the Docker network lab-observability" }
    }
}

function Start-Stack([string] $Group) {
    if ($Group -notin @("es", "kafka", "all")) { throw "Unknown group '$Group': use es, kafka or all." }
    Initialize-ObservabilityNetwork
    # Elasticsearch mounts certificate files (Docker would create empty folders for missing ones) and needs the
    # passwords
    Update-Certs
    Import-LabSecrets $true
    $recreate = @(Get-StaleCertsArgs)  # @(): a one-item list would come back as a plain string
    Write-Step "Starting Docker group '$Group' (first time downloads images, which takes a few minutes)"
    # --build: rebuilds the Java consumer image when its code changed (cached otherwise);
    # --remove-orphans: removes containers of services no longer in docker-compose.yml (the old Logstash)
    docker compose --profile $Group up -d --build --remove-orphans --wait @recreate | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Docker group '$Group' did not become healthy: try .\run.ps1 logs" }
}

# The Java Kafka client the Kafka suite's keywords send and read messages with (lab.client.KafkaTestClient, in
# the consumer's jar): built when it is missing or older than the Java sources. Unit tests are skipped here: they
# run with "mvn test" and in Jenkins' "Build: consumer" stage (which also packages the jar).
function Update-KafkaClient {
    $project = Join-Path $Root "kafka-pipeline\consumer-java"
    $jar = Join-Path $project "target\kafka-es-consumer.jar"
    if (Test-Path $jar) {
        $built = (Get-Item $jar).LastWriteTimeUtc
        $newer = @(Get-ChildItem (Join-Path $project "src\main"), (Join-Path $project "pom.xml") -Recurse -File |
            Where-Object { $_.LastWriteTimeUtc -gt $built })
        if ($newer.Count -eq 0) { return }
    }
    if (-not (Get-Command mvn -ErrorAction SilentlyContinue)) {
        throw "The Kafka tests send messages through a Java client built with Maven: install Java 17+ and Maven (mvn)"
    }
    Write-Step "Building the Java Kafka client (mvn package; unit tests run with mvn test)"
    & mvn -B -q -f (Join-Path $project "pom.xml") package -DskipTests | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Building the Java Kafka client failed" }
}

function Start-KafkaOnly {
    Write-Step "Starting Kafka only (Elasticsearch is skipped)"
    Initialize-ObservabilityNetwork
    Update-Certs
    $recreate = @(Get-StaleCertsArgs)  # @(): a one-item list would come back as a plain string
    docker compose --profile kafka up -d --wait @recreate kafka kafka-init | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Kafka did not become healthy: try .\run.ps1 logs" }
    # --wait counts kafka-init as ready once it runs (it has no health check), but the tests need the topics and
    # permissions it is still creating: wait until it has finished
    $code = docker wait lab-kafka-init
    if ($code -ne "0") { throw "kafka-init failed (exit $code): try .\run.ps1 logs kafka-init" }
}

function Start-GrpcServer([bool] $WithKafka) {
    if (Test-Port $GrpcPort) {
        throw "Port $GrpcPort is already in use: stop the gRPC server running there first."
    }
    Update-GrpcCode
    Update-Certs
    New-Item -ItemType Directory -Force $Results | Out-Null
    if ($WithKafka) { $env:KAFKA_BOOTSTRAP_SERVERS = "localhost:9092" } else { Remove-Item Env:KAFKA_BOOTSTRAP_SERVERS -ErrorAction SilentlyContinue }
    $proc = Start-Process -FilePath $Py -ArgumentList "grpc-service\server\employee_server.py" -PassThru -NoNewWindow `
        -RedirectStandardOutput (Join-Path $Results "grpc-server.out.log") -RedirectStandardError (Join-Path $Results "grpc-server.log")
    Remove-Item Env:KAFKA_BOOTSTRAP_SERVERS -ErrorAction SilentlyContinue
    for ($i = 0; $i -lt 40 -and -not (Test-Port $GrpcPort); $i++) {
        if ($proc.HasExited) { break }
        Start-Sleep -Milliseconds 250
    }
    if (-not (Test-Port $GrpcPort)) {
        Stop-GrpcServer $proc
        throw "gRPC server did not start: see results\grpc-server.log"
    }
    Write-Step "gRPC server started on port $GrpcPort with mTLS (process $($proc.Id), Kafka: $WithKafka)"
    return $proc
}

# The gRPC server for parallel runs: started once, left running in the background until "services-stop".
# Started through WMI rather than as a child of this script, so it holds none of this script's output pipes (a
# caller reading them would wait for the server to end) and is outside the Jenkins step's process tree (Jenkins
# stops the processes a step started when the step ends). It does not inherit this script's environment, so cmd
# sets what the server needs.
function Start-BackgroundGrpcServer([bool] $WithKafka) {
    Stop-BackgroundGrpcServer
    if (Test-Port $GrpcPort) { throw "Port $GrpcPort is already in use: stop the gRPC server running there first." }
    Update-GrpcCode
    Update-Certs
    New-Item -ItemType Directory -Force $Results | Out-Null
    $kafkaServers = if ($WithKafka) { "localhost:9092" } else { "" }
    # LAB_MUTANT: empty except during a mutation run (Invoke-Mutation); a mutant id is letters, digits and dashes.
    # LAB_FAULT: empty except in the chaos benchmark (e.g. grpc-slow:300)
    $mutant = if ($env:LAB_MUTANT) { $env:LAB_MUTANT } else { "" }
    if ($mutant -notmatch '^[a-z0-9-]*$') { throw "LAB_MUTANT '$mutant' is not a mutant id (mutation\mutants.json)" }
    $fault = Get-LabFault
    $line = "cmd.exe /c `"set PYTHONUTF8=1&& set GRPC_PORT=$GrpcPort&& set KAFKA_BOOTSTRAP_SERVERS=$kafkaServers&& set LAB_MUTANT=$mutant&& set LAB_FAULT=$fault&& " +
            "`"$Py`" grpc-service\server\employee_server.py > results\grpc-server.out.log 2> results\grpc-server.log`""
    $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
        -Arguments @{ CommandLine = $line; CurrentDirectory = $Root }
    if ($created.ReturnValue -ne 0) { throw "Could not start the gRPC server (WMI error $($created.ReturnValue))" }
    Set-Content -Path $GrpcPidFile -Value $created.ProcessId -Encoding ascii
    for ($i = 0; $i -lt 40 -and -not (Test-Port $GrpcPort); $i++) { Start-Sleep -Milliseconds 250 }
    if (-not (Test-Port $GrpcPort)) {
        Stop-BackgroundGrpcServer
        throw "gRPC server did not start: see results\grpc-server.log"
    }
    Write-Step "gRPC server started in the background on port $GrpcPort with mTLS (process $($created.ProcessId), Kafka: $WithKafka)"
}

# With the observability stack running, let Prometheus collect the gRPC server's final counts before it stops: a
# 1-second suite would otherwise often end between two scrapes (every 5 s). At most 7 s; nothing without Prometheus
function Wait-GrpcMetricsScraped {
    if (-not (Test-Port 9090)) { return }
    $since = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000
    # timestamp() of a plain selector is the scrape's time (of an expression, it would be the query's own time)
    $query = [uri]::EscapeDataString('timestamp(up{job="grpc-server"})')
    $deadline = (Get-Date).AddSeconds(7)
    while ((Get-Date) -lt $deadline) {
        try {
            $result = (Invoke-RestMethod "http://127.0.0.1:9090/api/v1/query?query=$query" -TimeoutSec 2).data.result
            if ($result -and [double]$result[0].value[1] -ge $since) { return }
        } catch { return }
        Start-Sleep -Milliseconds 500
    }
}

function Stop-BackgroundGrpcServer {
    if (-not (Test-Path $GrpcPidFile)) { return }
    $id = [int](Get-Content $GrpcPidFile -Raw)
    # Only our server: the saved process must still be the cmd running employee_server.py (ids get reused)
    $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq "cmd.exe" -and $_.CommandLine -like "*employee_server.py*" }
    if ($proc) {
        Wait-GrpcMetricsScraped
        taskkill /PID $id /T /F | Out-Null  # cmd and the Python server under it
        Write-Step "gRPC server stopped (process $id)"
    }
    Remove-Item $GrpcPidFile -Force
}

# The chaos benchmark's fault (stage 3 phase 3c; chaos\__init__.py): LAB_FAULT=<scenario>:<intensity>, or ""
function Get-LabFault {
    $fault = if ($env:LAB_FAULT -and $env:LAB_FAULT -ne "none") { $env:LAB_FAULT.Trim() } else { "" }
    if ($fault -notmatch '^[a-z0-9.:-]*$') { throw "LAB_FAULT '$fault' is not a fault: see .venv\Scripts\python.exe -m chaos list" }
    return $fault
}

# With LAB_FAULT set: checks it, applies what comes before the tests (es-starved), and starts what happens during
# them (pauses, the flood, memory) in the background, through WMI like the gRPC server so that a Jenkins step
# ending does not stop it. Its output goes to results\all\chaos.log, which the evidence keeps.
# Delays (grpc-slow, consumer-slow) need nothing here: the services read LAB_FAULT.
function Start-Chaos {
    $fault = Get-LabFault
    if (-not $fault) { return }
    Stop-Chaos
    & $Py -m chaos check $fault | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "LAB_FAULT '$fault' is not a fault: see .venv\Scripts\python.exe -m chaos list" }
    & $Py -m chaos before $fault | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Could not apply the fault $fault (see above)" }
    New-Item -ItemType Directory -Force (Join-Path $Results "all") | Out-Null
    $secrets = if ($env:LAB_SECRETS_FILE) { $env:LAB_SECRETS_FILE } else { "" }
    $line = "cmd.exe /c `"set PYTHONUTF8=1&& set LAB_FAULT=$fault&& set LAB_SECRETS_FILE=$secrets&& " +
            "`"$Py`" -m chaos during > results\all\chaos.log 2>&1`""
    $created = Invoke-CimMethod -ClassName Win32_Process -MethodName Create `
        -Arguments @{ CommandLine = $line; CurrentDirectory = $Root }
    if ($created.ReturnValue -ne 0) { throw "Could not start the fault $fault (WMI error $($created.ReturnValue))" }
    Set-Content -Path $ChaosPidFile -Value $created.ProcessId -Encoding ascii
    Write-Step "Fault $fault switched on (process $($created.ProcessId)): results\all\chaos.log"
}

# Everything back as it was: the background fault stopped, Elasticsearch and Kafka unpaused, CPUs unlimited
function Stop-Chaos {
    if (Test-Path $ChaosPidFile) {
        $id = [int](Get-Content $ChaosPidFile -Raw)
        # Only ours: the saved process must still be the cmd running chaos (ids get reused)
        $proc = Get-CimInstance Win32_Process -Filter "ProcessId = $id" -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -eq "cmd.exe" -and $_.CommandLine -like "*-m chaos during*" }
        if ($proc) { taskkill /PID $id /T /F | Out-Null; Write-Step "Fault stopped (process $id)" }
        Remove-Item $ChaosPidFile -Force
    }
    $fault = Get-LabFault
    if ($fault) { & $Py -m chaos after $fault | Out-Host }
}

# When this run's services started (UTC): Save-ServiceLogs keeps the consumer's log from then on only
function Set-RunStarted {
    New-Item -ItemType Directory -Force $Results | Out-Null
    Set-Content -Path $RunStartedFile -Value ([DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")) -Encoding ascii
}

# The services' logs of this run into results\<suite>\logs\ (stage 3 UC8: telemetry reduces them to templates;
# the evidence zip keeps them, after its secret scan): the gRPC server's, and the consumer's since the run began.
# Never stops a run: a log that cannot be read is left out.
function Save-ServiceLogs([string] $Suite) {
    $dir = Join-Path $Results "$Suite\logs"
    New-Item -ItemType Directory -Force $dir | Out-Null
    $grpc = @("grpc-server.out.log", "grpc-server.log") | ForEach-Object { Join-Path $Results $_ } | Where-Object { Test-Path $_ }
    if ($grpc) { Get-Content $grpc -Encoding UTF8 | Set-Content (Join-Path $dir "grpc-server.log") -Encoding UTF8 }
    $since = if (Test-Path $RunStartedFile) { (Get-Content $RunStartedFile -Raw).Trim() } else { "" }
    $running = docker ps --filter "name=^lab-kafka-consumer$" --format "{{.Names}}" 2>$null
    if ($running -and $since) {
        $previous = $ErrorActionPreference; $ErrorActionPreference = "Continue"
        try { docker logs --since $since lab-kafka-consumer 2>&1 | ForEach-Object { "$_" } |
                Set-Content (Join-Path $dir "consumer.log") -Encoding UTF8 }
        finally { $ErrorActionPreference = $previous }
    }
}

function Start-Services {
    # Everything the suites need, once, leaving out services whose tests are skipped (--skip, health check)
    Set-RunStarted
    $skipped = Get-SkippedServices
    $kafka = "kafka" -notin $skipped
    $es = "es" -notin $skipped
    if ($kafka -and $es) { Start-Stack "kafka" }   # Kafka, Elasticsearch and the Java consumer
    elseif ($kafka) { Start-KafkaOnly }
    elseif ($es) { Start-Stack "es" }
    # One server for the gRPC and end-to-end tests, publishing to Kafka (the end-to-end tests follow its events)
    if ("grpc" -notin $skipped) { Start-BackgroundGrpcServer $kafka }
    Start-Chaos
}

function Stop-GrpcServer($Proc) {
    if ($Proc -and -not $Proc.HasExited) {
        Wait-GrpcMetricsScraped
        Stop-Process -Id $Proc.Id -Force | Out-Null
        Write-Step "gRPC server stopped (process $($Proc.Id))"
    }
}

# The suites: Robot suite name (also the start of every test's long name in Xray), test folder, and the services
# EVERY test of the suite is tagged with (each test's [Tags] name the services it uses). "--skip <service>" (from
# a failed health check) on one of these skips the whole suite, so run.ps1 starts nothing for it. The Kafka suite
# also has Kafka-only tests (TC001, TC002, TC016-TC021): with "--skip es" they still run, against Kafka alone.
$Suites = [ordered]@{
    grpc  = @{ Name = "gRPC service";   Tests = "grpc-service\tests";        Services = @("grpc") }
    es    = @{ Name = "Elasticsearch";  Tests = "elasticsearch-tests\tests"; Services = @("es") }
    kafka = @{ Name = "Kafka pipeline"; Tests = "kafka-pipeline\tests";      Services = @("kafka") }
    e2e   = @{ Name = "End to end";     Tests = "end-to-end\tests";          Services = @("grpc", "kafka", "es") }
}

function Get-SkippedServices {
    # The values of --skip in the Robot arguments, e.g. ".\run.ps1 test kafka --skip es"
    $skipped = @()
    for ($i = 0; $i -lt $RobotArgs.Count - 1; $i++) {
        if ($RobotArgs[$i] -eq "--skip") { $skipped += $RobotArgs[$i + 1] }
    }
    return $skipped
}

function Assert-Suite([string] $Suite) {
    if (-not $Suites.Contains($Suite)) { throw "Say which suite: $($Suites.Keys -join ', ')." }
}

function Invoke-Robot([string] $Name, [string] $OutDir, [string] $Tests) {
    $outputDir = Join-Path $Results $OutDir
    # The PC's free memory as the suite starts (results\<suite>\host.json -> telemetry build.host): stage 3 tells
    # a slow build on a busy PC apart from a slow service. Never stops the run.
    & $Py -m telemetry host --suite $OutDir | Out-Null
    if ($Parallel -gt 1) {
        # Pabot: the suite's tests split over N processes, results merged into the usual output.xml, log and
        # report. No PabotLib server: the tests share no locks, and two Pabot runs at once must not clash on its port.
        # Run from the suite's results folder: Pabot keeps a .pabotsuitenames file in the current folder, which
        # suites running at the same time must not share.
        Write-Step "Running $Name tests in $Parallel parallel processes (Pabot)"
        New-Item -ItemType Directory -Force $outputDir | Out-Null
        Remove-Item -Recurse -Force (Join-Path $outputDir "pabot_results") -ErrorAction SilentlyContinue
        Push-Location $outputDir
        try {
            & $Py -m pabot.pabot --testlevelsplit --processes $Parallel --no-pabotlib `
                --name $Name --outputdir $outputDir @RobotArgs (Join-Path $Root $Tests) | Out-Host
        } finally { Pop-Location }
    } else {
        Write-Step "Running $Name tests"
        & $Py -m robot --name $Name --outputdir $outputDir @RobotArgs $Tests | Out-Host
    }
    return $LASTEXITCODE
}

function Invoke-Suite([string] $Suite) {
    if (-not $Suites.Contains($Suite)) { throw "Unknown suite '$Suite': use grpc, es, kafka, e2e or all." }
    $s = $Suites[$Suite]
    if ($Suite -eq "e2e" -and $Parallel -gt 1) {
        # E2E002 and E2E003 work on the employee E2E001 creates (a suite variable): one process, in order
        Write-Step "End-to-end tests depend on each other: they run in order, not in parallel"
        $script:Parallel = 1
    }
    $skipped = @($s.Services | Where-Object { $_ -in (Get-SkippedServices) })
    if ($skipped) {
        # Every test of the suite is tagged with one of these services, so Robot skips them all (and their suite
        # setup): nothing to start
        Write-Step "Skipping the $($s.Name) tests: $($skipped -join ', ') skipped, so no services are started"
        return Invoke-Robot $s.Name $Suite $s.Tests
    }
    # The Kafka keywords need the Java client (the health check only lists topics, through Python)
    if ($Suite -eq "kafka" -and $Command -ne "health") { Update-KafkaClient }
    if ($NoStart) {
        # Started once by "services" for all suites: just check the gRPC server is there for the suites using it
        if ("grpc" -in $s.Services -and -not (Test-Port $GrpcPort)) {
            throw "No gRPC server on port $($GrpcPort): run .\run.ps1 services first (or leave out --no-start)."
        }
        return Invoke-Robot $s.Name $Suite $s.Tests
    }
    switch ($Suite) {
        "grpc" {
            $server = Start-GrpcServer $false
            try { return Invoke-Robot $s.Name $Suite $s.Tests } finally { Stop-GrpcServer $server }
        }
        "es" { Start-Stack "es"; return Invoke-Robot $s.Name $Suite $s.Tests }
        "kafka" {
            if ("es" -in (Get-SkippedServices)) {
                # Only the Kafka-only tests run: start Kafka (and its topics), not Elasticsearch and the consumer
                Start-KafkaOnly
            } else {
                Start-Stack "kafka"
            }
            return Invoke-Robot $s.Name $Suite $s.Tests
        }
        "e2e" {
            Start-Stack "kafka"
            $server = Start-GrpcServer $true
            try { return Invoke-Robot $s.Name $Suite $s.Tests } finally { Stop-GrpcServer $server }
        }
    }
}

function Merge-Results {
    $outputs = $Suites.Keys | ForEach-Object { Join-Path $Results "$_\output.xml" } | Where-Object { Test-Path $_ }
    if (-not $outputs) { throw "No suite results to combine: run a suite first." }
    Write-Step "Combining $(@($outputs).Count) suite results into results\all"
    & $Py -m robot.rebot --name "gRPC Kafka Elasticsearch lab" --outputdir (Join-Path $Results "all") --output output.xml $outputs | Out-Null
    # rebot exits with the number of failed tests: only 252 and above mean it could not combine them
    if ($LASTEXITCODE -ge 252) { throw "Combining the results failed" }
    Save-ServiceLogs "all"
}

# --- Health check ------------------------------------------------------------------------------
# Each service has a test tagged healthcheck in its suite (grpc, es, kafka). The status file says, per service,
# whether its health checks passed; the Jenkins jobs skip the tests tagged with an unhealthy service.

function Get-RobotTotals([string] $Output) {
    $total = ([xml](Get-Content $Output -Raw -Encoding UTF8)).robot.statistics.total.stat
    return @{ passed = [int]$total.pass; failed = [int]$total.fail; skipped = [int]$total.skip }
}

function Invoke-HealthCheck {
    # SIMULATE_UNHEALTHY (lab-healthcheck parameter): that service's health check test fails, to test the pipelines
    $simulated = if ($env:SIMULATE_UNHEALTHY) { $env:SIMULATE_UNHEALTHY.Trim().ToLower() } else { "none" }
    if ($simulated -notin @("none", "grpc", "es", "kafka")) {
        throw "SIMULATE_UNHEALTHY is '$simulated': use none, grpc, es or kafka."
    }
    if ($simulated -ne "none") { Write-Host "Simulating a $simulated outage (SIMULATE_UNHEALTHY)" -ForegroundColor Yellow }
    $baseArgs = @("--include", "healthcheck", "--variable", "SIMULATE_UNHEALTHY:$simulated") + $RobotArgs
    $services = [ordered]@{}
    foreach ($suite in @("grpc", "es", "kafka")) {
        # Each service on its own: Kafka's health check (tagged kafka only) runs with "--skip es", so it needs
        # neither Elasticsearch nor the consumer
        $script:RobotArgs = if ($suite -eq "kafka") { $baseArgs + @("--skip", "es") } else { $baseArgs }
        $output = Join-Path $Results "$suite\output.xml"
        Remove-Item $output -ErrorAction SilentlyContinue
        $problem = $null
        try { Invoke-Suite $suite | Out-Null } catch { $problem = $_.Exception.Message }
        if (Test-Path $output) {
            $totals = Get-RobotTotals $output
            $healthy = $totals.passed -gt 0 -and $totals.failed -eq 0
        } else {
            $totals = @{ passed = 0; failed = 0; skipped = 0 }
            $healthy = $false
            if (-not $problem) { $problem = "no results" }
        }
        $entry = [ordered]@{ status = $(if ($healthy) { "PASS" } else { "FAIL" }) }
        foreach ($k in @("passed", "failed", "skipped")) { $entry[$k] = $totals[$k] }
        if ($problem) { $entry["problem"] = $problem }
        $services[$suite] = $entry
        $colour = if ($healthy) { "Green" } else { "Red" }
        Write-Host ("{0,-6} {1}{2}" -f $suite, $services[$suite].status, $(if ($problem) { "  ($problem)" } else { "" })) -ForegroundColor $colour
    }
    $status = [ordered]@{
        time      = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        build     = $env:BUILD_URL
        simulated = $simulated
        services  = $services
    }
    $file = Join-Path $Results "healthcheck.json"
    # UTF-8 without a byte order mark, so any JSON reader can load it
    [System.IO.File]::WriteAllText($file, ($status | ConvertTo-Json -Depth 4), (New-Object System.Text.UTF8Encoding $false))
    Write-Step "Health status written to results\healthcheck.json"
    $unhealthy = @($services.Keys | Where-Object { $services[$_].status -ne "PASS" })
    if ($unhealthy) { Write-Host "Unhealthy: $($unhealthy -join ', ')" -ForegroundColor Red; return 1 }
    return 0
}

# --- Xray preview and tags ---------------------------------------------------------------------
# Results are published to Xray only by the Jenkins pipelines (jenkins/). Locally you can preview what a
# pipeline would send (written to results\<suite>\xray-preview.json), and add the tests' Xray keys as tags.

function Show-XrayPreview([string] $Suite) {
    if ($Suite -ne "all") { Assert-Suite $Suite }  # all: the merged results (results\all), one Test Execution
    $project = if ($env:XRAY_PROJECT_KEY) { $env:XRAY_PROJECT_KEY } else { "SCRUM" }
    & $Py -m xray_publisher publish --suite $Suite --project $project --plan "(preview)" `
        --dry-run (Join-Path $Results "$Suite\xray-preview.json") | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Preview failed" }
}

function Show-EvidencePreview([string] $Suite) {
    if ($Suite -ne "all") { Assert-Suite $Suite }
    # As in Jenkins: the telemetry first, so the preview zip holds it; without it the evidence still goes
    & $Py -m telemetry build --suite $Suite | Out-Host
    if ($LASTEXITCODE -ne 0) { Write-Warning "No telemetry: the evidence would be uploaded without it (see above)" }
    & $Py -m evidence preview --suite $Suite | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Evidence preview failed" }
}

# Telemetry: a suite's (or all) last results -> results\<suite>\telemetry.json and a summary; or the summary of
# a downloaded evidence zip, telemetry.json or folder of zips (older zips are read from their output.xml)
function Show-Telemetry([string] $Target) {
    if (-not $Target) { throw "Say which: a suite (grpc, es, kafka, e2e, all), an evidence zip, or a folder of zips." }
    if ($Target -in @("grpc", "es", "kafka", "e2e", "all")) {
        & $Py -m telemetry build --suite $Target | Out-Host
        # With the observability stack running, Grafana's Test trends shows it too (as job "local")
        if ($LASTEXITCODE -eq 0 -and (Test-Port 9091)) { & $Py -m telemetry push --suite $Target | Out-Host }
    } else {
        & $Py -m telemetry summary $Target | Out-Host
    }
    if ($LASTEXITCODE -ne 0) { throw "Telemetry failed: see the line above" }
}

# Mutation runs (stage 3 phase 3d, docs/design/stage-3-machine-learning.md section 10): all suites once with no
# mutant (the baseline), then once per mutant with LAB_MUTANT set, which switches a deliberate bug on in the gRPC
# server or the Java consumer. Each run's output.xml is kept in results\mutation\<mutant>\, then python -m ml
# mutation builds the kill matrix: which tests catch which mutant. Publishes nothing (no Xray, no S3): the failures
# here are the point. A mutant's run failing tests is expected; a run with no results is reported.
function Invoke-Mutation([string] $Which) {
    $all = @((Get-Content (Join-Path $Root "mutation\mutants.json") -Raw | ConvertFrom-Json).mutants)
    if (-not $Which -or $Which -eq "all") { $chosen = $all } else {
        $names = $Which -split ","
        $unknown = @($names | Where-Object { $_ -notin $all.id })
        if ($unknown) { throw "Unknown mutant(s): $($unknown -join ', '): see mutation\mutants.json" }
        $chosen = @($all | Where-Object { $_.id -in $names })
    }
    $runs = @("none") + @($chosen | ForEach-Object { $_.id })
    $out = Join-Path $Results "mutation"
    Remove-Item -Recurse -Force $out -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force $out | Out-Null
    $workers = if ($Parallel -gt 1) { $Parallel } else { 4 }
    $missing = @()
    try {
        foreach ($m in $runs) {
            Write-Step "Mutation run $([array]::IndexOf($runs, $m) + 1) of $($runs.Count): $m"
            if ($m -eq "none") { Remove-Item Env:LAB_MUTANT -ErrorAction SilentlyContinue } else { $env:LAB_MUTANT = $m }
            foreach ($s in @($Suites.Keys) + @("all")) {
                Remove-Item (Join-Path $Results "$s\output.xml") -ErrorAction SilentlyContinue
            }
            # A separate PowerShell, as "test all --parallel" would be run by hand; it inherits LAB_MUTANT, and
            # Docker recreates the consumer when LAB_MUTANT changes
            & powershell -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath test all --parallel $workers |
                Out-File (Join-Path $out "$m.console.log") -Encoding utf8
            $output = Join-Path $Results "all\output.xml"
            if (Test-Path $output) {
                New-Item -ItemType Directory -Force (Join-Path $out $m) | Out-Null
                Copy-Item $output (Join-Path $out "$m\output.xml")
                Write-Host "  results kept in results\mutation\$m"
            } else {
                $missing += $m
                Write-Warning "No results for $m (see results\mutation\$m.console.log)"
            }
        }
    } finally {
        Remove-Item Env:LAB_MUTANT -ErrorAction SilentlyContinue
        # Back to the code without mutants: the consumer is recreated without LAB_MUTANT on its next start
        Stop-BackgroundGrpcServer
    }
    if (@($chosen | Where-Object { $_.component -eq "consumer" })) {
        Write-Step "Recreating the consumer without a mutant"
        Start-Stack "kafka"
    }
    & $Py -m ml mutation --results $out --json (Join-Path $out "kill-matrix.json") | Out-Host
    if ($missing) { throw "No results for: $($missing -join ', ')" }
}

# Observability (docs/design/stage-2-observability.md): the always-on Prometheus, Pushgateway and Grafana of
# observability\docker-compose.yml, a Docker project of their own (lab-observability)
$ObservabilityCompose = Join-Path $Root "observability\docker-compose.yml"
$PrometheusImage = "prom/prometheus:v3.17.0"

function Invoke-Observability([string] $Action) {
    # docker compose needs Grafana's password for every command on this project, not only "up"
    Import-LabSecrets ($Action -eq "up")
    switch ($Action) {
        "up" {
            if (-not $env:GRAFANA_ADMIN_PASSWORD) {
                throw "grafana_admin_password is missing from the lab secrets file: run .\run.ps1 secrets to add it."
            }
            Test-ObservabilityConfig
            Initialize-ObservabilityNetwork
            Write-Step "Starting Prometheus, Pushgateway and Grafana (they keep running; stop: observability down)"
            docker compose -f $ObservabilityCompose up -d --wait | Out-Host
            if ($LASTEXITCODE -ne 0) { throw "The observability stack did not start: docker compose -f observability\docker-compose.yml logs" }
            Write-Host "Grafana     http://127.0.0.1:3000  (user admin; password: grafana_admin_password in the lab secrets file)"
            Write-Host "Prometheus  http://127.0.0.1:9090/targets"
            Write-Host "Pushgateway http://127.0.0.1:9091"
        }
        "down" { docker compose -f $ObservabilityCompose down | Out-Host }  # the volumes (30 days of data) stay
        "status" {
            docker compose -f $ObservabilityCompose ps | Out-Host
            if (-not (Test-Port 9090)) { Write-Host "Prometheus is not running: .\run.ps1 observability up"; return }
            $targets = (Invoke-RestMethod "http://127.0.0.1:9090/api/v1/targets?state=active").data.activeTargets
            Write-Host ""
            foreach ($t in $targets | Sort-Object { $_.labels.job }) {
                $why = if ($t.lastError) { "  ($($t.lastError))" } else { "" }
                "{0,-16} {1,-5} {2}{3}" -f $t.labels.job, $t.health, $t.scrapeUrl, $why
            }
            Write-Host "(the lab's targets are down whenever the lab stack or the gRPC server is: that is expected)"
        }
        "check" { Test-ObservabilityConfig; Write-Host "Observability configuration OK" }
        default { throw "Say which: observability up, down, status or check." }
    }
}

# Prometheus' configuration and rules (promtool, in the Prometheus image) and the dashboards (made from
# observability\grafana\make_dashboards.py and not edited by hand)
function Test-ObservabilityConfig {
    Assert-Venv
    $config = Join-Path $Root "observability\prometheus"
    docker run --rm --entrypoint promtool -v "${config}:/etc/prometheus:ro" $PrometheusImage check config /etc/prometheus/prometheus.yml | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Prometheus' configuration has errors (above)" }
    & $Py (Join-Path $Root "observability\grafana\make_dashboards.py") --check | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "The dashboards differ from make_dashboards.py (above)" }
}

function Test-Evidence([string] $Path) {
    if (-not $Path) { throw "Say which evidence zip (as downloaded from S3), or a folder holding manifest.json." }
    & $Py -m evidence verify $Path | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Evidence check failed: see the lines above (a file changed, added or missing)" }
}

function Add-XrayTags([string] $Suite) {
    Assert-Suite $Suite
    $project = if ($env:XRAY_PROJECT_KEY) { $env:XRAY_PROJECT_KEY } else { "SCRUM" }
    & $Py -m xray_publisher tags --suite $Suite --project $project | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Adding the Xray key tags failed" }
}

# xray-create: Robot's dry run reads the tests and their keywords without executing anything (no Docker or
# gRPC server needed), so the tests' definitions come out as they do from a real run.
function New-XrayTests([string] $Suite) {
    Assert-Suite $Suite
    if ($Suite -in @("grpc", "e2e")) { Update-GrpcCode }  # their libraries import the generated gRPC code
    $s = $Suites[$Suite]
    $out = Join-Path $Results "xray-create\$Suite"
    Write-Step "Reading the $($s.Name) tests (Robot dry run: nothing is executed)"
    & $Py -m robot --dryrun --name $s.Name --outputdir $out --log NONE --report NONE $s.Tests | Out-Null
    if (-not (Test-Path (Join-Path $out "output.xml"))) { throw "Robot dry run failed for $Suite" }
    $project = if ($env:XRAY_PROJECT_KEY) { $env:XRAY_PROJECT_KEY } else { "SCRUM" }
    & $Py -m xray_publisher create --suite $Suite --project $project --output (Join-Path $out "output.xml") | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Creating the Xray tests failed" }
}

# The passwords, when the secrets file exists (the commands that need them insist on it)
Import-LabSecrets

switch ($Command) {
    "setup" {
        if (-not (Test-Path $Py)) {
            Write-Step "Creating .venv"
            py -3.13 -m venv .venv
            if ($LASTEXITCODE -ne 0) { python -m venv .venv }
        }
        Write-Step "Installing requirements"
        & $Py -m pip install --upgrade pip --quiet
        & $Py -m pip install -r requirements.txt --quiet
        if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
        Update-GrpcCode
        Update-Certs
        New-LabSecrets
        Write-Step "Setup complete. Try: .\run.ps1 test grpc"
    }
    "up" { if (-not $Target) { throw "Say which group: es, kafka or all." }; Start-Stack $Target }
    "down" { Stop-Chaos; Stop-BackgroundGrpcServer; docker compose --profile all down }
    "clean" { docker compose --profile all down -v }
    "status" {
        docker compose --profile all ps
        Write-Host ""
        foreach ($s in @(@("Elasticsearch", 9200), @("Kafka", 9092), @("gRPC server", $GrpcPort), @("Kibana", 5601), @("Kafka UI", 8081))) {
            $state = if (Test-Port $s[1]) { "up" } else { "down" }
            "{0,-14} localhost:{1,-5} {2}" -f $s[0], $s[1], $state
        }
    }
    "logs" { if ($Target) { docker compose --profile all logs -f --tail 100 $Target } else { docker compose --profile all logs -f --tail 100 } }
    "certs" { Assert-Venv; Update-Certs ($Target -eq "renew") }
    "secrets" { Assert-Venv; New-LabSecrets }
    "grpc-server" {
        Assert-Venv; Update-GrpcCode; Update-Certs
        if ($Kafka) { $env:KAFKA_BOOTSTRAP_SERVERS = "localhost:9092" }
        & $Py grpc-service\server\employee_server.py
    }
    "test" {
        Assert-Venv
        if (-not $Target) { throw "Say which suite: grpc, es, kafka, e2e or all." }
        if ($Target -eq "all" -and $Parallel -gt 1) {
            # The four suites at the same time, each in its own PowerShell with N Pabot processes, against
            # services started once (as the Jenkins pipelines do with parallel stages)
            Start-Services
            $failed = @()
            try {
                $quoted = @($RobotArgs | ForEach-Object { '"' + ($_ -replace '"', '\"') + '"' }) -join " "
                $runs = [ordered]@{}
                foreach ($s in $Suites.Keys) {
                    $runArgs = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" test $s --no-start --parallel $Parallel $quoted"
                    $runs[$s] = Start-Process powershell -ArgumentList $runArgs -PassThru -NoNewWindow `
                        -RedirectStandardOutput (Join-Path $Results "$s.console.log") `
                        -RedirectStandardError (Join-Path $Results "$s.console.err.log")
                    $null = $runs[$s].Handle  # keeps the exit code readable after the process ends
                }
                Write-Step "Running $($Suites.Count) suites at the same time: output in results\<suite>.console.log"
                foreach ($s in $runs.Keys) {
                    $runs[$s].WaitForExit()
                    $rc = $runs[$s].ExitCode
                    Write-Host ("{0,-6} {1}" -f $s, $(if ($rc -eq 0) { "passed" } else { "FAILED (exit $rc)" }))
                    if ($rc -ne 0) { $failed += $s }
                }
            } finally { Stop-Chaos; Stop-BackgroundGrpcServer }
            Merge-Results
            if ($failed.Count -gt 0) { Write-Host "Failed suites: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
            Write-Host "All suites passed. Report: results\all\report.html" -ForegroundColor Green
        } elseif ($Target -eq "all") {
            Set-RunStarted
            $failed = @()
            foreach ($s in $Suites.Keys) {
                $rc = Invoke-Suite $s
                if ($rc -ne 0) { $failed += $s }
            }
            Merge-Results
            if ($failed.Count -gt 0) { Write-Host "Failed suites: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
            Write-Host "All suites passed. Report: results\all\report.html" -ForegroundColor Green
        } else {
            if (-not $NoStart) { Set-RunStarted }
            $rc = Invoke-Suite $Target
            # One suite on its own (not one of several started by "services"): its logs go with its results
            if (-not $NoStart) { Save-ServiceLogs $Target }
            Write-Host "Report: results\$Target\report.html"
            exit $rc
        }
    }
    "services" {
        Assert-Venv
        # "services --skip es": the Target position takes the first word after the command
        if ($Target) { $script:RobotArgs = @($Target) + $RobotArgs }
        Start-Services
    }
    "services-stop" { Stop-Chaos; Stop-BackgroundGrpcServer }
    "xray-preview" { Assert-Venv; Show-XrayPreview $Target }
    # exit 0: rebot leaves the number of failed tests as the exit code, which Jenkins would take as a failed step
    "combine" { Assert-Venv; Merge-Results; Write-Host "Report: results\all\report.html"; exit 0 }
    "health" { Assert-Venv; exit (Invoke-HealthCheck) }
    "xray-tags" { Assert-Venv; Add-XrayTags $Target }
    "evidence-preview" { Assert-Venv; Show-EvidencePreview $Target }
    "evidence-verify" { Assert-Venv; Test-Evidence $Target }
    "telemetry" { Assert-Venv; Show-Telemetry $Target }
    "observability" { Invoke-Observability $Target }
    "mutation" { Assert-Venv; Invoke-Mutation $Target }
    # Stage 3 (ml\README.md): the arguments go to python -m ml as they are
    "ml" { Assert-Venv; & $Py -m ml $Target @RobotArgs; exit $LASTEXITCODE }
    "xray-create" { Assert-Venv; New-XrayTests $Target }
    default { Get-Help $PSCommandPath -Full | Out-Null; (Get-Content $PSCommandPath -TotalCount 44) | Select-Object -Skip 1 -First 42 }
}
