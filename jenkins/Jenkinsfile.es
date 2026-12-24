// Jenkins pipeline: Robot tests for Elasticsearch ingestion and queries.
// Results go to Xray Test Set "Elasticsearch", as a new Test Execution in the TEST_PLAN Test Plan.
// The stages are in jenkins/lab-pipeline.groovy; job setup is in jenkins/README.md.

node('lab-windows') {
    checkout scm
    def lab = load 'jenkins/lab-pipeline.groovy'
    lab.run(suites: ['es'], usesDocker: true)
}
