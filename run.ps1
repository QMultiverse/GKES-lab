<#
  One entry point for the lab. Run from this folder:  .\run.ps1 <command> [options]
  (or run.cmd <command> if PowerShell scripts are blocked on this computer)

  setup                      create .venv, install requirements, generate the gRPC code
  up <es|kafka|all>          start a Docker group and wait until it is healthy
  down                       stop all containers (data kept)
  clean                      stop all containers and delete their data
  status                     show containers and service health
  logs [service]             follow container logs (elasticsearch, kafka, logstash, ...)
  grpc-server [-Kafka]       run the gRPC server in this window (-Kafka: publish events to Kafka)
  test <suite> [robot args]  run one suite: grpc | es | kafka | e2e | all
                             e.g. .\run.ps1 test grpc --include smoke
                             Docker groups the suite needs are started for you.
  combine                    merge the suites' last results into results\all (report.html, log.html)
  xray-preview <suite>       show what Jenkins would publish to Xray for a suite's last results
                             (written to results\<suite>\xray-preview.json; nothing is uploaded)
  xray-tags <suite>          add the tests' Xray keys (e.g. SCRUM-20) as tags in the suite's .robot file
                             (reads Xray only; review with git diff, then commit)
  xray-create <suite>        create the suite's missing Xray tests from the .robot file, without running
                             them, and tag them (writes to Xray: shows the plan and asks first)
                             Only the Jenkins pipelines publish to Xray: see jenkins\README.md
#>
param(
    [Parameter(Position = 0)] [string] $Command = "help",
    [Parameter(Position = 1)] [string] $Target = "",
    [switch] $Kafka,
    [Parameter(ValueFromRemainingArguments = $true)] [string[]] $RobotArgs = @()
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
Set-Location $Root
$Py = Join-Path $Root ".venv\Scripts\python.exe"
$Results = Join-Path $Root "results"
$GrpcPort = 50051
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

function Test-Port([int] $Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try { return $client.ConnectAsync("localhost", $Port).Wait(500) } catch { return $false } finally { $client.Dispose() }
}

function Start-Stack([string] $Group) {
    if ($Group -notin @("es", "kafka", "all")) { throw "Unknown group '$Group': use es, kafka or all." }
    Write-Step "Starting Docker group '$Group' (first time downloads images, which takes a few minutes)"
    docker compose --profile $Group up -d --wait | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Docker group '$Group' did not become healthy: try .\run.ps1 logs" }
}

function Start-GrpcServer([bool] $WithKafka) {
    if (Test-Port $GrpcPort) {
        throw "Port $GrpcPort is already in use: stop the gRPC server running there first."
    }
    Update-GrpcCode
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
    Write-Step "gRPC server started on port $GrpcPort (process $($proc.Id), Kafka: $WithKafka)"
    return $proc
}

function Stop-GrpcServer($Proc) {
    if ($Proc -and -not $Proc.HasExited) {
        Stop-Process -Id $Proc.Id -Force | Out-Null
        Write-Step "gRPC server stopped (process $($Proc.Id))"
    }
}

# The suites: Robot suite name (also the start of every test's long name in Xray) and test folder
$Suites = [ordered]@{
    grpc  = @{ Name = "gRPC service";   Tests = "grpc-service\tests" }
    es    = @{ Name = "Elasticsearch";  Tests = "elasticsearch-tests\tests" }
    kafka = @{ Name = "Kafka pipeline"; Tests = "kafka-pipeline\tests" }
    e2e   = @{ Name = "End to end";     Tests = "end-to-end\tests" }
}

function Assert-Suite([string] $Suite) {
    if (-not $Suites.Contains($Suite)) { throw "Say which suite: $($Suites.Keys -join ', ')." }
}

function Invoke-Robot([string] $Name, [string] $OutDir, [string] $Tests) {
    Write-Step "Running $Name tests"
    & $Py -m robot --name $Name --outputdir (Join-Path $Results $OutDir) @RobotArgs $Tests | Out-Host
    return $LASTEXITCODE
}

function Invoke-Suite([string] $Suite) {
    if (-not $Suites.Contains($Suite)) { throw "Unknown suite '$Suite': use grpc, es, kafka, e2e or all." }
    $s = $Suites[$Suite]
    switch ($Suite) {
        "grpc" {
            $server = Start-GrpcServer $false
            try { return Invoke-Robot $s.Name $Suite $s.Tests } finally { Stop-GrpcServer $server }
        }
        "es" { Start-Stack "es"; return Invoke-Robot $s.Name $Suite $s.Tests }
        "kafka" { Start-Stack "kafka"; return Invoke-Robot $s.Name $Suite $s.Tests }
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
}

# --- Xray preview and tags ---------------------------------------------------------------------
# Results are published to Xray only by the Jenkins pipelines (jenkins/). Locally you can preview what a
# pipeline would send (written to results\<suite>\xray-preview.json), and add the tests' Xray keys as tags.

function Show-XrayPreview([string] $Suite) {
    Assert-Suite $Suite
    $project = if ($env:XRAY_PROJECT_KEY) { $env:XRAY_PROJECT_KEY } else { "SCRUM" }
    & $Py -m xray_publisher publish --suite $Suite --project $project --plan "(preview)" `
        --dry-run (Join-Path $Results "$Suite\xray-preview.json") | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "Preview failed" }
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
        Write-Step "Setup complete. Try: .\run.ps1 test grpc"
    }
    "up" { if (-not $Target) { throw "Say which group: es, kafka or all." }; Start-Stack $Target }
    "down" { docker compose --profile all down }
    "clean" { docker compose --profile all down -v }
    "status" {
        docker compose --profile all ps
        Write-Host ""
        foreach ($s in @(@("Elasticsearch", 9200), @("Kafka", 9092), @("Logstash API", 9600), @("gRPC server", $GrpcPort), @("Kibana", 5601), @("Kafka UI", 8081))) {
            $state = if (Test-Port $s[1]) { "up" } else { "down" }
            "{0,-14} localhost:{1,-5} {2}" -f $s[0], $s[1], $state
        }
    }
    "logs" { if ($Target) { docker compose --profile all logs -f --tail 100 $Target } else { docker compose --profile all logs -f --tail 100 } }
    "grpc-server" {
        Assert-Venv; Update-GrpcCode
        if ($Kafka) { $env:KAFKA_BOOTSTRAP_SERVERS = "localhost:9092" }
        & $Py grpc-service\server\employee_server.py
    }
    "test" {
        Assert-Venv
        if (-not $Target) { throw "Say which suite: grpc, es, kafka, e2e or all." }
        if ($Target -eq "all") {
            $failed = @()
            foreach ($s in $Suites.Keys) {
                $rc = Invoke-Suite $s
                if ($rc -ne 0) { $failed += $s }
            }
            Merge-Results
            if ($failed.Count -gt 0) { Write-Host "Failed suites: $($failed -join ', ')" -ForegroundColor Red; exit 1 }
            Write-Host "All suites passed. Report: results\all\report.html" -ForegroundColor Green
        } else {
            $rc = Invoke-Suite $Target
            Write-Host "Report: results\$Target\report.html"
            exit $rc
        }
    }
    "xray-preview" { Assert-Venv; Show-XrayPreview $Target }
    "combine" { Assert-Venv; Merge-Results; Write-Host "Report: results\all\report.html" }
    "xray-tags" { Assert-Venv; Add-XrayTags $Target }
    "xray-create" { Assert-Venv; New-XrayTests $Target }
    default { Get-Help $PSCommandPath -Full | Out-Null; (Get-Content $PSCommandPath -TotalCount 23) | Select-Object -Skip 1 -First 21 }
}
