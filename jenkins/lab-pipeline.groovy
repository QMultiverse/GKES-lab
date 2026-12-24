// Shared pipeline for the lab's suites, loaded by jenkins/Jenkinsfile.<suite>:
//   setup -> run the Robot suite -> Robot report in Jenkins -> publish to Xray -> stop Docker
//
// Runs on a Windows agent with Docker Desktop and Python 3.13 (see jenkins/README.md).
// Xray: the suite's tests go to its Test Set, and the run becomes a new Test Execution inside the
// Test Plan named by TEST_PLAN (reused if it exists, created if not). The Python side is xray_publisher.
//
// The job's parameters are set in Jenkins (job → Configure → This project is parameterized), not here:
// this script never calls properties(), because that would overwrite what is configured in Jenkins.
//   LAB_ENVIRONMENT  required  label for the run (e.g. squad, SI): Robot metadata and variable
//                              ${LAB_ENVIRONMENT}, and the Xray Test Environment (it must exist in Xray)
//   TEST_PLAN        optional  default Regression
//   PUBLISH_TO_XRAY  optional  default on
//   STOP_DOCKER      optional  default on

def run(Map cfg) {
    String suite = cfg.suite
    boolean usesDocker = cfg.usesDocker

    String environment = params.LAB_ENVIRONMENT?.trim()
    if (!environment) {
        error "LAB_ENVIRONMENT is not set: add it in the job's Configure page under 'This project is " +
              "parameterized' (see jenkins/README.md)"
    }

    def buildEnv = [
        "LAB_SUITE=${suite}",
        "LAB_ENVIRONMENT=${environment}",
        "TEST_PLAN=${params.TEST_PLAN?.trim() ?: 'Regression'}",
        "XRAY_PROJECT_KEY=${env.XRAY_PROJECT_KEY ?: 'SCRUM'}",
    ]
    currentBuild.displayName = "#${currentBuild.number} ${environment}"
    String results = "results/${suite}"

    withEnv(buildEnv) {
        try {
            stage('Setup') {
                // Results from an earlier build must never be published as this build's
                powershell 'Remove-Item -Recurse -Force "results\\$env:LAB_SUITE" -ErrorAction SilentlyContinue; exit 0'
                powershell '.\\run.ps1 setup'
            }

            stage("Test: ${suite}") {
                // Failed tests make the build UNSTABLE and the pipeline carries on, so they still reach Xray
                catchError(buildResult: 'UNSTABLE', stageResult: 'UNSTABLE') {
                    powershell '''
                        .\\run.ps1 test $env:LAB_SUITE --variable "LAB_ENVIRONMENT:$env:LAB_ENVIRONMENT" `
                            --metadata "Environment:$env:LAB_ENVIRONMENT"
                    '''
                }
            }

            stage('Robot report') {
                if (fileExists("${results}/output.xml")) {
                    robot outputPath: results, passThreshold: 100.0, unstableThreshold: 0.0,
                          outputFileName: 'output.xml', logFileName: 'log.html', reportFileName: 'report.html'
                } else {
                    error "No Robot results in ${results}: the suite did not run (see the Test stage log)"
                }
            }

            stage('Publish to Xray') {
                if (params.PUBLISH_TO_XRAY == false) {
                    echo 'PUBLISH_TO_XRAY is off: nothing published'
                    return
                }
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
                String[] parts = summary.split('\\|')
                String key = parts[0]
                String untagged = parts.length > 1 ? parts[1] : '0'
                currentBuild.description = "Xray: ${key} in plan '${env.TEST_PLAN}', environment ${env.LAB_ENVIRONMENT}" +
                    (untagged != '0' ? "; ${untagged} tests without a key tag (see the Publish log)" : '')
                archiveArtifacts artifacts: "${results}/xray-result.json", allowEmptyArchive: true
            }
        } finally {
            stage('Cleanup') {
                if (!usesDocker) {
                    echo 'No Docker containers to stop for this suite'
                } else if (params.STOP_DOCKER != false) {
                    powershell '.\\run.ps1 down'
                } else {
                    echo 'STOP_DOCKER is off: Docker containers left running'
                }
            }
        }
    }
}

return this
