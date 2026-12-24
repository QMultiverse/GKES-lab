// Shared pipeline for the lab's suites, loaded by jenkins/Jenkinsfile.<name>, for one suite or several in a row
// (run), and for the health check job (healthcheck, Jenkinsfile.healthcheck):
//   setup -> build the Java consumer (kafka, e2e) -> health status -> run each Robot suite -> Robot report
//   -> publish each suite to Xray -> stop Docker
//
//   lab.run(suites: ['grpc'], usesDocker: false)                          one suite (Jenkinsfile.grpc)
//   lab.run(suites: ['grpc', 'kafka', 'es', 'e2e'], usesDocker: true)     all of them in turn (Jenkinsfile.all)
//
// Runs on a Windows agent with Docker Desktop and Python 3.13 (see jenkins/README.md).
// Xray: each suite's tests go to its own Test Set, and each suite's run becomes its own Test Execution inside
// the Test Plan named by TEST_PLAN (reused if it exists, created if not). The Python side is xray_publisher.
// Failed tests make the build UNSTABLE and the next suite still runs; a suite that produced no results at
// all (e.g. Docker did not start) fails the build after the other suites are published.
//
// The job's parameters are set in Jenkins (job → Configure → This project is parameterized), not here:
// this script never calls properties(), because that would overwrite what is configured in Jenkins.
//   LAB_ENVIRONMENT  required  label for the run (e.g. squad, SI): Robot metadata and variable
//                              ${LAB_ENVIRONMENT}, and the Xray Test Environment (it must exist in Xray)
//   TEST_PLAN        optional  default Regression
//   PUBLISH_TO_XRAY  optional  default on
//   STOP_DOCKER      optional  default on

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
    currentBuild.displayName = "#${currentBuild.number} ${environment}"
    // One suite: its own report. Several: run.ps1 combine merges them into results/all.
    String report = suites.size() == 1 ? "results/${suites[0]}" : 'results/all'

    withEnv(buildEnv) {
        try {
            stage('Setup') {
                // Results from an earlier build must never be published as this build's
                powershell '''
                    foreach ($s in ($env:LAB_SUITES -split ' ') + 'all') {
                        Remove-Item -Recurse -Force "results\\$s" -ErrorAction SilentlyContinue
                    }
                    .\\run.ps1 setup
                '''
            }

            // The Java Kafka -> Elasticsearch consumer: its unit tests run before any suite that needs it
            // (run.ps1 then builds its Docker image when the suite starts the kafka group)
            if (suites.contains('kafka') || suites.contains('e2e')) {
                stage('Build: consumer') {
                    try {
                        powershell 'mvn -B -f kafka-pipeline\\consumer-java\\pom.xml clean test'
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

            for (String suite : suites) {
                stage("Test: ${suite}") {
                    withEnv(["LAB_SUITE=${suite}", "LAB_SKIP=${health.unhealthy.join(' ')}"]) {
                        // Failed tests make the build UNSTABLE and the pipeline carries on, so they still reach Xray
                        catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
                            powershell '''
                                # --skip <service>: Robot skips the tests tagged with it (see the suites' Test Tags)
                                $skip = @()
                                foreach ($s in ($env:LAB_SKIP -split ' ' | Where-Object { $_ })) { $skip += @('--skip', $s) }
                                .\\run.ps1 test $env:LAB_SUITE --variable "LAB_ENVIRONMENT:$env:LAB_ENVIRONMENT" `
                                    --metadata "Environment:$env:LAB_ENVIRONMENT" @skip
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

            stage('Robot report') {
                if (!ran) {
                    error "No Robot results: no suite ran (see the Test stage logs)"
                }
                if (suites.size() > 1) {
                    powershell '.\\run.ps1 combine'
                }
                robot outputPath: report, passThreshold: 100.0, unstableThreshold: 0.0,
                      outputFileName: 'output.xml', logFileName: 'log.html', reportFileName: 'report.html'
            }

            stage('Publish to Xray') {
                if (params.PUBLISH_TO_XRAY == false) {
                    echo 'PUBLISH_TO_XRAY is off: nothing published'
                } else {
                    List published = []
                    for (String suite : ran) {
                        published.add("${suite} ${publish(suite)}")
                    }
                    currentBuild.description = "Xray, plan '${env.TEST_PLAN}', environment ${env.LAB_ENVIRONMENT}: " +
                        published.join(', ')
                }
                if (missing) {
                    error "No results from ${missing.join(', ')}: the suite did not run (see its Test stage log)"
                }
            }
        } finally {
            stage('Cleanup') {
                if (!usesDocker) {
                    echo 'No Docker containers to stop for this job'
                } else if (params.STOP_DOCKER != false) {
                    powershell '.\\run.ps1 down'
                } else {
                    echo 'STOP_DOCKER is off: Docker containers left running'
                }
            }
        }
    }
}

// Publishes one suite's results as a new Test Execution. Returns e.g. "SCRUM-41" or "SCRUM-41 (3 untagged)".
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

// The lab-healthcheck job (Jenkinsfile.healthcheck): runs the healthcheck tests of grpc, es and kafka and archives
// results/healthcheck.json for the other jobs. Nothing goes to Xray: the same tests are published by the suite jobs.
// Meant to run hourly (Build periodically), with STOP_DOCKER unticked so the stack stays up.
def healthcheck() {
    currentBuild.displayName = "#${currentBuild.number}"
    int rc = 0
    try {
        stage('Setup') {
            powershell '''
                foreach ($s in 'grpc', 'es', 'kafka', 'all') {
                    Remove-Item -Recurse -Force "results\\$s" -ErrorAction SilentlyContinue
                }
                Remove-Item -Force results\\healthcheck.json -ErrorAction SilentlyContinue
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

return this
