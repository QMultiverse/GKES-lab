*** Settings ***
Documentation    End-to-end flow across all three projects:
...              gRPC employee service -> Kafka (topic grpc-employee-events) -> Java consumer -> Elasticsearch.
...              Needs the kafka stack (run.ps1 up kafka) and the gRPC server started with
...              KAFKA_BOOTSTRAP_SERVERS=localhost:9092; run.ps1 test e2e does both.
Library          Collections
Library          ../../grpc-service/client/GrpcEmployeeLibrary.py
Library          ../../kafka-pipeline/libraries/ElasticsearchVerificationLibrary.py
Suite Setup      Connect To Services
Suite Teardown   Disconnect From Services
Test Tags        e2e

*** Variables ***
${GRPC_HOST}       localhost
${GRPC_PORT}       50051
${ES_HOST}         localhost
${ES_PORT}         9200
${EVENTS_INDEX}    kafka-messages-grpc-employee-events-*
${TIMEOUT}         90

*** Test Cases ***
E2E001: Created Employee Reaches Elasticsearch
    [Documentation]    An employee created through gRPC is published to Kafka and indexed by the Java consumer,
    ...                which adds the salary category.
    [Tags]    SCRUM-77    smoke    grpc    kafka    es
    ${employee}=    Create Employee    ${NAME}    ${EMAIL}    Engineering    31    82000
    ${event}=    Wait For Employee Event    employee_created
    Should Be Equal As Integers    ${event}[id]    ${employee}[id]
    Should Be Equal    ${event}[name]    ${NAME}
    Should Be Equal    ${event}[department]    Engineering
    Should Be Equal    ${event}[source]    grpc-employee-service
    Should Be Equal    ${event}[salary_category]    high
    Should Be Equal    ${event}[pipeline]    kafka-to-elasticsearch
    Set Suite Variable    ${EMPLOYEE_ID}    ${employee}[id]

E2E002: Updated Employee Reaches Elasticsearch
    [Documentation]    An update through gRPC produces a second event with the new values.
    [Tags]    SCRUM-78    grpc    kafka    es
    Skip If    not ${EMPLOYEE_ID}    E2E001 did not create the employee
    Update Employee    ${EMPLOYEE_ID}    ${NAME}    ${EMAIL}    Sales    32    65000
    ${event}=    Wait For Employee Event    employee_updated
    Should Be Equal    ${event}[department]    Sales
    Should Be Equal    ${event}[salary_category]    standard

E2E003: Deleted Employee Reaches Elasticsearch
    [Documentation]    A delete through gRPC produces a final event, and the employee is gone from the service.
    [Tags]    SCRUM-79    grpc    kafka    es
    Skip If    not ${EMPLOYEE_ID}    E2E001 did not create the employee
    ${result}=    Delete Employee    ${EMPLOYEE_ID}
    Should Be True    ${result}[success]
    ${event}=    Wait For Employee Event    employee_deleted
    Should Be Equal As Integers    ${event}[id]    ${EMPLOYEE_ID}
    Run Keyword And Expect Error    *NOT_FOUND*    Get Employee By ID    ${EMPLOYEE_ID}

*** Keywords ***
Connect To Services
    Connect To GRPC Server    ${GRPC_HOST}    ${GRPC_PORT}
    Connect To Elasticsearch    ${ES_HOST}    ${ES_PORT}
    # A unique e-mail per run, so events from earlier runs never match
    ${run_id}=    Evaluate    __import__('time').strftime('%Y%m%d%H%M%S')
    Set Suite Variable    ${NAME}    E2E Employee ${run_id}
    Set Suite Variable    ${EMAIL}    e2e.${run_id}@company.com
    Set Suite Variable    ${EMPLOYEE_ID}    ${0}

Disconnect From Services
    Disconnect From GRPC Server
    Disconnect From Elasticsearch

Wait For Employee Event
    [Documentation]    Waits until Elasticsearch holds the event of this type for this run's employee.
    [Arguments]    ${event_type}
    ${query}=    Evaluate
    ...    {"query": {"bool": {"filter": [{"term": {"email.keyword": $EMAIL}}, {"term": {"event_type.keyword": $event_type}}]}}}
    ${events}=    Wait For Kafka Messages In Elasticsearch    ${EVENTS_INDEX}    ${1}    ${TIMEOUT}    ${query}
    RETURN    ${events}[0]
