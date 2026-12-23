// Shared pipeline for the lab's suites, loaded by jenkins/Jenkinsfile.<suite>:
//   setup -> run the Robot suite -> Robot report in Jenkins -> publish to Xray -> stop Docker
//
// Runs on a Windows agent with Docker Desktop and Python 3.13 (see jenkins/README.md).
// Xray: the suite's tests go to its Test Set, and the run becomes a new Test Execution inside the
// Test Plan named by TEST_PLAN (reused if it exists, created if not). The Python side is xray_publisher.

def run(Map cfg) {
    String suite = cfg.suite
    boolean usesDocker = cfg.usesDocker

    properties([
        disableConcurrentBuilds(),
        buildDiscarder(logRotator(numToKeepStr: '30')),
        parameters([
            string(name: 'TEST_PLAN', defaultValue: 'Regression',
                   description: 'Xray Test Plan name: reused if one with this exact name exists, created if not'),
            string(name: 'TEST_ENVIRONMENT', defaultValue: 'jenkins',
                   description: 'Xray test environment recorded on the Test Execution'),
            booleanParam(name: 'PUBLISH_TO_XRAY', defaultValue: true,
                         description: 'Publish the results to Xray (project XRAY_PROJECT_KEY, default SCRUM)'),
            booleanParam(name: 'STOP_DOCKER', defaultValue: true,
                         description: 'Stop the Docker containers after the run'),
        ]),
    ])

    // On a job's very first build the parameters are not defined yet: fall back to the defaults
    def buildEnv = [
        "LAB_SUITE=${suite}",
        "TEST_PLAN=${params.TEST_PLAN ?: 'Regression'}",
        "TEST_ENVIRONMENT=${params.TEST_ENVIRONMENT ?: 'jenkins'}",
        "XRAY_PROJECT_KEY=${env.XRAY_PROJECT_KEY ?: 'SCRUM'}",
    ]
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
                    powershell '.\\run.ps1 test $env:LAB_SUITE'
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
                withCredentials([usernamePassword(credentialsId: 'xray-cloud-api',
                                                  usernameVariable: 'XRAY_CLIENT_ID',
                                                  passwordVariable: 'XRAY_CLIENT_SECRET')]) {
                    powershell '''
                        & .\\.venv\\Scripts\\python.exe -m xray_publisher publish --suite $env:LAB_SUITE `
                            --project $env:XRAY_PROJECT_KEY --plan $env:TEST_PLAN --environment $env:TEST_ENVIRONMENT `
                            --result-file "results\\$env:LAB_SUITE\\xray-result.json"
                        exit $LASTEXITCODE
                    '''
                }
                String key = powershell(returnStdout: true, script:
                    '(Get-Content "results\\$env:LAB_SUITE\\xray-result.json" -Raw | ConvertFrom-Json).testExecution').trim()
                currentBuild.description = "Xray: ${key} in plan '${env.TEST_PLAN}'"
                archiveArtifacts artifacts: "${results}/xray-result.json", allowEmptyArchive: true
            }
        } finally {
            stage('Cleanup') {
                if (usesDocker && params.STOP_DOCKER != false) {
                    powershell '.\\run.ps1 down'
                } else {
                    echo 'Docker left running'
                }
            }
        }
    }
}

return this
