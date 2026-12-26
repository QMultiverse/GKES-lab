// Shared pipeline for the lab's suites, loaded by jenkins/Jenkinsfile.<name>, for one suite or several at the
// same time (run), and for the health check job (healthcheck, Jenkinsfile.healthcheck):
//   setup -> build the Java consumer (kafka, e2e) -> health status -> [start services] -> run the Robot suite(s)
//   -> Robot report -> publish to Xray, in one upload -> evidence to S3 -> stop Docker
//
//   lab.run(suites: ['grpc'], usesDocker: false)                          one suite (Jenkinsfile.grpc)
//   lab.run(suites: ['grpc', 'kafka', 'es', 'e2e'], usesDocker: true)     all of them at once (Jenkinsfile.all)
//
// Several suites: the services are started once, then the suites run at the same time as parallel stages
// (Test: grpc, Test: kafka, ...), and their results are merged and published together.
// Within a suite, PARALLEL_TESTS tests run at the same time (Pabot); the end-to-end tests always run in order.
//
// Runs on a Windows agent with Docker Desktop and Python 3.13 (see jenkins/README.md).
// Xray: one Test Execution per build, inside the Test Plan named by TEST_PLAN (reused if it exists, created if
// not), with each test in its own suite's Test Set and a log of just that test as its evidence. The Python side
// is xray_publisher. Failed tests make the build UNSTABLE and the other suites carry on; a suite that produced
// no results at all (e.g. Docker did not start) fails the build after the others are published.
// Evidence: the build's results and a manifest with each file's SHA-256 go, as one zip, to the S3 evidence bucket (the Python
// side is evidence/; the bucket is set up by hand, infra/README.md). If S3 cannot take them the build is UNSTABLE.
// The zip also holds the build's telemetry (telemetry/: tests, waits, build as data), for observability and ML.
// The telemetry is also pushed to Pushgateway (observability/: Grafana's Test trends), with a warning if it is down.
//
// The job's parameters are set in Jenkins (job → Configure → This project is parameterized), not here:
// this script never calls properties(), because that would overwrite what is configured in Jenkins.
//   LAB_ENVIRONMENT  required  label for the run (e.g. squad, SI): Robot metadata and variable
//                              ${LAB_ENVIRONMENT}, and the Xray Test Environment (it must exist in Xray)
//   TEST_PLAN        optional  default Regression
//   PUBLISH_TO_XRAY  optional  default on
//   STOP_DOCKER      optional  default on
//   PARALLEL_TESTS   optional  default 1: how many tests of a suite run at the same time (Pabot)
//   UPLOAD_EVIDENCE  optional  default on: upload the build's evidence to S3
// Jenkins settings (Manage Jenkins -> System -> Global properties), not parameters: EVIDENCE_BUCKET and
// EVIDENCE_REGION. Without EVIDENCE_BUCKET no evidence is uploaded. Credential aws-evidence: the S3 key.

def run(Map cfg) {
    List suites = cfg.suites
    boolean usesDocker = cfg.usesDocker

    String environment = params.LAB_ENVIRONMENT?.trim()
    if (!environment) {
        error "LAB_ENVIRONMENT is not set: add it in the job's Configure page under 'This project is " +
              "parameterized' (see jenkins/README.md)"
    }

    def buildEnv = [
        "LAB_SUITES=${suites.join(' ')}",
        "LAB_ENVIRONMENT=${environment}",
        "TEST_PLAN=${params.TEST_PLAN?.trim() ?: 'Regression'}",
        "XRAY_PROJECT_KEY=${env.XRAY_PROJECT_KEY ?: 'SCRUM'}",
    ]
    String parallelTests = (params.PARALLEL_TESTS ?: '1').toString().trim()
    if (!(parallelTests ==~ /[1-9][0-9]*/)) {
        error "PARALLEL_TESTS is '${parallelTests}': use a whole number, 1 or more"
    }
    currentBuild.displayName = "#${currentBuild.number} ${environment}"
    // One suite: its own report. Several: run.ps1 combine merges them into results/all.
    String report = suites.size() == 1 ? "results/${suites[0]}" : 'results/all'

    withEnv(buildEnv) { withLabSecrets {
        try {
            stage('Setup') {
                // Results from an earlier build must never be published as this build's
                powershell '''
                    foreach ($s in ($env:LAB_SUITES -split ' ') + 'all') {
                        Remove-Item -Recurse -Force "results\\$s" -ErrorAction SilentlyContinue
                    }
                    # Fresh lab certificates for every build (setup makes them): none are kept or stored in Jenkins
                    Remove-Item -Recurse -Force certs -ErrorAction SilentlyContinue
                    .\\run.ps1 setup
                '''
            }

            // The Java Kafka -> Elasticsearch consumer and the Java Kafka client the Kafka keywords use (one jar):
            // the unit tests run before any suite that needs them, and "package" builds the jar the client runs
            // from (run.ps1 then builds the consumer's Docker image when the suite starts the kafka group)
            if (suites.contains('kafka') || suites.contains('e2e')) {
                stage('Build: consumer') {
                    try {
                        powershell 'mvn -B -f kafka-pipeline\\consumer-java\\pom.xml clean package'
                    } finally {
                        junit testResults: 'kafka-pipeline/consumer-java/target/surefire-reports/*.xml',
                              allowEmptyResults: true
                    }
                }
            }

            // Services whose health check failed in the last lab-healthcheck run: their tests are skipped
            Map health = [unhealthy: [], note: '']
            stage('Health status') {
                health = healthStatus()
            }

            withEnv(["LAB_SKIP=${health.unhealthy.join(' ')}", "LAB_PARALLEL=${parallelTests}"]) {
                if (suites.size() == 1) {
                    // One suite: run.ps1 starts what it needs
                    testSuite(suites[0], health, false)
                } else {
                    // Several: start everything once, then the suites at the same time
                    stage('Start services') {
                        powershell '''
                            $skip = @()
                            foreach ($s in ($env:LAB_SKIP -split ' ' | Where-Object { $_ })) { $skip += @('--skip', $s) }
                            .\\run.ps1 services @skip
                        '''
                    }
                    // A closure per suite: loop variables must be copied first, or every branch sees the last one
                    Map branches = [:]
                    for (String suite : suites) {
                        String name = suite
                        branches[name] = { testSuite(name, health, true) }
                    }
                    stage('Tests') {
                        parallel branches
                    }
                }
            }

            // Pipeline steps such as fileExists cannot run inside findAll { }: plain loop
            List ran = []
            List missing = []
            for (String suite : suites) {
                if (fileExists("results/${suite}/output.xml")) {
                    ran.add(suite)
                } else {
                    missing.add(suite)
                }
            }

            String results = ''
            stage('Robot report') {
                if (!ran) {
                    error "No Robot results: no suite ran (see the Test stage logs)"
                }
                if (suites.size() > 1) {
                    powershell '.\\run.ps1 combine'
                }
                // Per suite "gRPC service 15/15, Kafka pipeline 14/15, ...", for the build description: the suites
                // are s1-s1, s1-s2, ... in merged results, s1 in a single suite's
                String suiteIds = suites.size() > 1 ? '^s1-s[0-9]+$' : '^s1$'
                results = powershell(returnStdout: true, script: """
                    \$x = [xml](Get-Content '${report}\\output.xml' -Raw -Encoding UTF8)
                    \$stats = @(\$x.robot.statistics.suite.stat | Where-Object { \$_.id -match '${suiteIds}' })
                    (\$stats | ForEach-Object { "\$(\$_.name) \$(\$_.pass)/\$([int]\$_.pass + [int]\$_.fail + [int]\$_.skip)" }) -join ', '
                """).trim()
                robot outputPath: report, passThreshold: 100.0, unstableThreshold: 0.0,
                      outputFileName: 'output.xml', logFileName: 'log.html', reportFileName: 'report.html'
            }

            String published = suites.size() == 1 ? suites[0] : 'all'
            // The build's S3 evidence folder, decided now so the Xray Test Execution can name it
            String evidencePrefix = evidenceEnabled() ?
                powershell(returnStdout: true, script: '.\\.venv\\Scripts\\python.exe -m evidence prefix').trim() : ''
            currentBuild.description = "${results}."
            stage('Publish to Xray') {
                if (params.PUBLISH_TO_XRAY == false) {
                    echo 'PUBLISH_TO_XRAY is off: nothing published'
                } else {
                    // One upload: one suite's results, or all of them merged (run.ps1 combine, results/all)
                    String execution
                    withEnv(["EVIDENCE_PREFIX=${evidencePrefix}"]) {
                        execution = publish(published)
                    }
                    currentBuild.description = "${results}. Xray ${execution}, plan '${env.TEST_PLAN}', " +
                        "environment ${env.LAB_ENVIRONMENT}."
                }
            }
            stage('Publish evidence') {
                // Failed tests are evidence too: this runs whatever the results
                String uploaded = uploadEvidence(published, evidencePrefix)
                if (uploaded) {
                    currentBuild.description += " Evidence in S3: ${uploaded}"
                }
                if (missing) {
                    error "No results from ${missing.join(', ')}: the suite did not run (see its Test stage log)"
                }
            }
        } finally {
            stage('Cleanup') {
                // The gRPC server "services" started in the background, if any
                powershell '.\\run.ps1 services-stop'
                if (!usesDocker) {
                    echo 'No Docker containers to stop for this job'
                } else if (params.STOP_DOCKER != false) {
                    powershell '.\\run.ps1 down'
                } else {
                    echo 'STOP_DOCKER is off: Docker containers left running'
                }
            }
        }
    } }
}

// The lab passwords (security/lab_secrets.py) for run.ps1: the lab-secrets credential, a Secret file holding a copy
// of the secrets file (see jenkins/README.md). run.ps1 finds it through LAB_SECRETS_FILE and hands the passwords to
// the containers and the Robot tests; Jenkins deletes its copy when the block ends. No password is ever printed.
def withLabSecrets(Closure body) {
    withCredentials([file(credentialsId: 'lab-secrets', variable: 'LAB_SECRETS_FILE')]) {
        body()
    }
}

// Runs one suite in its own stage. noStart: the services were started once by "Start services" (several suites
// at the same time). LAB_SKIP and LAB_PARALLEL come from the caller's environment.
def testSuite(String suite, Map health, boolean noStart) {
    stage("Test: ${suite}") {
        withEnv(["LAB_SUITE=${suite}", "LAB_NO_START=${noStart ? '--no-start' : ''}"]) {
            // Failed tests make the build UNSTABLE and the pipeline carries on, so they still reach Xray
            catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
                powershell '''
                    # --skip <service>: Robot skips the tests tagged with it (see the suites' [Tags])
                    $more = @('--parallel', $env:LAB_PARALLEL)
                    if ($env:LAB_NO_START) { $more += $env:LAB_NO_START }
                    foreach ($s in ($env:LAB_SKIP -split ' ' | Where-Object { $_ })) { $more += @('--skip', $s) }
                    .\\run.ps1 test $env:LAB_SUITE --variable "LAB_ENVIRONMENT:$env:LAB_ENVIRONMENT" `
                        --metadata "Environment:$env:LAB_ENVIRONMENT" @more
                '''
            }
            if (health.unhealthy && fileExists("results/${suite}/output.xml")) {
                int skipped = powershell(returnStdout: true, script: '''
                    @(Select-String -Path "results\\$env:LAB_SUITE\\output.xml" `
                        -Pattern "<status status=.SKIP.[^>]*>Test skipped using '").Count
                ''').trim() as Integer
                if (skipped > 0) {
                    unstable "${skipped} ${suite} tests skipped: ${health.note}"
                }
            }
        }
    }
}

// Publishes one suite's results, or all suites' merged results ('all'), as a new Test Execution. Returns e.g. "SCRUM-41" or "SCRUM-41 (3 untagged)".
def publish(String suite) {
    String outcome = ''
    withEnv(["LAB_SUITE=${suite}"]) {
        // Xray API key for the tests and results; Jira API token to attach the Robot reports
        withCredentials([usernamePassword(credentialsId: 'xray-cloud-api',
                                          usernameVariable: 'XRAY_CLIENT_ID',
                                          passwordVariable: 'XRAY_CLIENT_SECRET'),
                         usernamePassword(credentialsId: 'jira-api',
                                          usernameVariable: 'JIRA_USER',
                                          passwordVariable: 'JIRA_API_TOKEN')]) {
            powershell '''
                $publishArgs = @('--suite', $env:LAB_SUITE, '--project', $env:XRAY_PROJECT_KEY,
                                 '--plan', $env:TEST_PLAN,
                                 '--result-file', "results\\$env:LAB_SUITE\\xray-result.json")
                # Windows PowerShell drops empty arguments, so pass --environment only when set
                if ($env:LAB_ENVIRONMENT) { $publishArgs += @('--environment', $env:LAB_ENVIRONMENT) }
                & .\\.venv\\Scripts\\python.exe -u -m xray_publisher publish @publishArgs
                exit $LASTEXITCODE
            '''
        }
        // "<Test Execution key>|<number of tests without a key tag>"
        String summary = powershell(returnStdout: true, script: '''
            $r = Get-Content "results\\$env:LAB_SUITE\\xray-result.json" -Raw | ConvertFrom-Json
            "$($r.testExecution)|$(@($r.untagged).Count)"
        ''').trim()
        archiveArtifacts artifacts: "results/${suite}/xray-result.json", allowEmptyArchive: true
        String[] parts = summary.split('\\|')
        String key = parts.length > 0 ? parts[0].trim() : ''
        String untagged = parts.length > 1 ? parts[1] : '0'
        // No Test Execution: every test was skipped (unhealthy service), so nothing was published
        outcome = key ? key + (untagged != '0' ? " (${untagged} untagged)" : '') : 'skipped, nothing published'
    }
    return outcome
}

// The last lab-healthcheck result (Copy Artifact plugin), as [unhealthy: ['kafka', ...], note: '...'].
// No result, or one older than HEALTHCHECK_MAX_AGE_MINUTES (default 70, for the hourly lab-healthcheck): nothing is
// skipped, every test runs.
def healthStatus() {
    String job = env.HEALTHCHECK_JOB ?: 'lab-healthcheck'
    int maxAge = (params.HEALTHCHECK_MAX_AGE_MINUTES ?: env.HEALTHCHECK_MAX_AGE_MINUTES ?: '70') as Integer
    powershell 'Remove-Item -Recurse -Force health-status -ErrorAction SilentlyContinue; exit 0'
    copyArtifacts(projectName: job, selector: lastCompleted(), filter: 'results/healthcheck.json',
                  target: 'health-status', flatten: true, optional: true)
    // "none", or "<age in minutes>|<unhealthy services, comma separated>|<healthcheck build URL>|<simulated>"
    String status = powershell(returnStdout: true, script: '''
        $f = "health-status\\healthcheck.json"
        if (-not (Test-Path $f)) { "none"; exit 0 }
        $h = Get-Content $f -Raw | ConvertFrom-Json
        $age = [int][math]::Floor(((Get-Date).ToUniversalTime() - ([datetime]$h.time).ToUniversalTime()).TotalMinutes)
        $bad = @($h.services.PSObject.Properties | Where-Object { $_.Value.status -ne 'PASS' } | ForEach-Object { $_.Name })
        "$age|$($bad -join ',')|$($h.build)|$($h.simulated)"
    ''').trim()

    if (status == 'none') {
        echo "No ${job} result yet: every test runs"
        return [unhealthy: [], note: '']
    }
    String[] parts = status.split('\\|', -1)
    int age = parts[0] as Integer
    List unhealthy = []
    for (String service : parts[1].split(',')) {
        if (service.trim()) {
            unhealthy.add(service.trim())
        }
    }
    String simulated = parts.length > 3 ? parts[3].trim() : ''
    String source = "${job}, ${age} min ago (${parts[2]})" +
        (simulated && simulated != 'none' ? ", simulated ${simulated} outage" : '')
    if (age > maxAge) {
        echo "The last ${job} result is ${age} min old (more than ${maxAge}): every test runs"
        return [unhealthy: [], note: '']
    }
    if (!unhealthy) {
        echo "All services healthy (${source})"
        return [unhealthy: [], note: '']
    }
    String note = "${unhealthy.join(', ')} failed the health check (${source})"
    echo "${note}: tests tagged ${unhealthy.join(' or ')} are skipped"
    return [unhealthy: unhealthy, note: note]
}

// True when this build uploads evidence: UPLOAD_EVIDENCE not unticked, and the bucket configured in Jenkins
def evidenceEnabled() {
    return params.UPLOAD_EVIDENCE != false && env.EVIDENCE_BUCKET?.trim()
}

// Uploads a suite's results (or 'all', the merged ones) to the S3 evidence bucket, into prefix (empty: decided by
// the upload), and checks the Jenkins key cannot delete them. Returns the S3 folder, or '' when nothing was
// uploaded. An upload that fails makes the build UNSTABLE, not FAILED: the tests' own result stands.
def uploadEvidence(String suite, String prefix) {
    if (params.UPLOAD_EVIDENCE == false) {
        echo 'UPLOAD_EVIDENCE is off: no evidence uploaded'
        return ''
    }
    if (!env.EVIDENCE_BUCKET?.trim()) {
        echo 'EVIDENCE_BUCKET is not set (Manage Jenkins -> System -> Global properties): no evidence uploaded. ' +
             'See infra/README.md'
        return ''
    }
    // Telemetry first (results/<suite>/telemetry.json: tests, waits, build), so the evidence zip holds it. It is
    // not essential: if it cannot be made, a warning, and the evidence is uploaded without it
    // (docs/design/stage-1-build-telemetry.md)
    withEnv(["LAB_SUITE=${suite}"]) {
        int telemetry = powershell(returnStatus: true,
            script: '& .\\.venv\\Scripts\\python.exe -u -m telemetry build --suite $env:LAB_SUITE; exit $LASTEXITCODE')
        if (telemetry != 0) {
            echo 'WARNING: no telemetry for this build (the reason is above); the evidence is uploaded without it'
        } else {
            // Observability: the build's figures to Pushgateway, for Grafana's Test trends dashboard. Optional,
            // like the telemetry: a warning if the observability stack is not running
            // (docs/design/stage-2-observability.md)
            int pushed = powershell(returnStatus: true,
                script: '& .\\.venv\\Scripts\\python.exe -u -m telemetry push --suite $env:LAB_SUITE; exit $LASTEXITCODE')
            if (pushed != 0) {
                echo 'WARNING: telemetry not pushed to Pushgateway (is the observability stack running? ' +
                     '.\\run.ps1 observability up); the build carries on'
            }
        }
    }
    String uploaded = ''
    catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE', message: 'Evidence not uploaded to S3') {
        withEnv(["LAB_SUITE=${suite}", "EVIDENCE_PREFIX=${prefix}"]) {
            withCredentials([usernamePassword(credentialsId: 'aws-evidence',
                                              usernameVariable: 'AWS_ACCESS_KEY_ID',
                                              passwordVariable: 'AWS_SECRET_ACCESS_KEY')]) {
                powershell '''
                    $evidenceArgs = @('upload', '--suite', $env:LAB_SUITE,
                                      '--result-file', "results\\$env:LAB_SUITE\\evidence-result.json")
                    # Windows PowerShell drops empty arguments, so pass --prefix only when set
                    if ($env:EVIDENCE_PREFIX) { $evidenceArgs += @('--prefix', $env:EVIDENCE_PREFIX) }
                    & .\\.venv\\Scripts\\python.exe -u -m evidence @evidenceArgs
                    exit $LASTEXITCODE
                '''
            }
            archiveArtifacts artifacts: "results/${suite}/evidence-result.json", allowEmptyArchive: true
            uploaded = powershell(returnStdout: true, script: '''
                (Get-Content "results\\$env:LAB_SUITE\\evidence-result.json" -Raw | ConvertFrom-Json).prefix
            ''').trim()
        }
    }
    return uploaded
}

// The lab-healthcheck job (Jenkinsfile.healthcheck): runs the healthcheck tests of grpc, es and kafka and archives
// results/healthcheck.json for the other jobs. Nothing goes to Xray: the same tests are published by the suite jobs.
// Evidence goes to S3 only when something is unhealthy (an hourly job would otherwise upload 24 times a day).
// Meant to run hourly (Build periodically), with STOP_DOCKER unticked so the stack stays up.
def healthcheck() {
    currentBuild.displayName = "#${currentBuild.number}"
    int rc = 0
    withLabSecrets {
    try {
        stage('Setup') {
            powershell '''
                foreach ($s in 'grpc', 'es', 'kafka', 'all') {
                    Remove-Item -Recurse -Force "results\\$s" -ErrorAction SilentlyContinue
                }
                Remove-Item -Force results\\healthcheck.json -ErrorAction SilentlyContinue
                # Fresh lab certificates for every build (setup makes them): none are kept or stored in Jenkins
                Remove-Item -Recurse -Force certs -ErrorAction SilentlyContinue
                .\\run.ps1 setup
            '''
        }
        stage('Health check') {
            // SIMULATE_UNHEALTHY (Choice parameter none/grpc/es/kafka): that service's health check fails on purpose
            String simulate = params.SIMULATE_UNHEALTHY?.trim() ?: 'none'
            if (simulate != 'none') {
                currentBuild.displayName = "#${currentBuild.number} simulated ${simulate} outage"
            }
            withEnv(["SIMULATE_UNHEALTHY=${simulate}"]) {
                rc = powershell(returnStatus: true, script: '.\\run.ps1 health')
            }
            archiveArtifacts artifacts: 'results/healthcheck.json', allowEmptyArchive: false
            currentBuild.description = powershell(returnStdout: true, script: '''
                $h = Get-Content results\\healthcheck.json -Raw | ConvertFrom-Json
                $d = ($h.services.PSObject.Properties | ForEach-Object { "$($_.Name) $($_.Value.status)" }) -join ', '
                if ($h.simulated -and $h.simulated -ne 'none') { $d += " (simulated $($h.simulated) outage)" }
                $d
            ''').trim()
        }
        stage('Robot report') {
            powershell '.\\run.ps1 combine'
            robot outputPath: 'results/all', passThreshold: 100.0, unstableThreshold: 0.0,
                  outputFileName: 'output.xml', logFileName: 'log.html', reportFileName: 'report.html'
        }
        if (rc != 0) {
            stage('Publish evidence') {
                String uploaded = uploadEvidence('all', '')
                if (uploaded) {
                    currentBuild.description += ". Evidence in S3: ${uploaded}"
                }
            }
            error "Unhealthy: ${currentBuild.description}"
        }
    } finally {
        stage('Cleanup') {
            if (params.STOP_DOCKER != false) {
                powershell '.\\run.ps1 down'
            } else {
                echo 'STOP_DOCKER is off: the stack stays up for the next run'
            }
        }
    }
    }
}

return this
