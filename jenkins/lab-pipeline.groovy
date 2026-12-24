// Shared pipeline for the lab's suites, loaded by jenkins/Jenkinsfile.<name>, for one suite or several in a row:
//   setup -> run each Robot suite -> Robot report in Jenkins -> publish each suite to Xray -> stop Docker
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

            for (String suite : suites) {
                stage("Test: ${suite}") {
                    withEnv(["LAB_SUITE=${suite}"]) {
                        // Failed tests make the build UNSTABLE and the pipeline carries on, so they still reach Xray
                        catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
                            powershell '''
                                .\\run.ps1 test $env:LAB_SUITE --variable "LAB_ENVIRONMENT:$env:LAB_ENVIRONMENT" `
                                    --metadata "Environment:$env:LAB_ENVIRONMENT"
                            '''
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
        String untagged = parts.length > 1 ? parts[1] : '0'
        outcome = parts[0] + (untagged != '0' ? " (${untagged} untagged)" : '')
    }
    return outcome
}

return this
