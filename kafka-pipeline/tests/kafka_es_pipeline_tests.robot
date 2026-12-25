*** Settings ***
Documentation    Kafka to Elasticsearch Integration Tests
...              End-to-end tests for Kafka -> Logstash -> Elasticsearch pipeline
Suite Setup      Setup Kafka ES Pipeline
Suite Teardown   Teardown Kafka ES Pipeline
# Each test sends and finds only its own messages (test_id), so tests can run in parallel (Pabot)
Test Setup       Use Own Test Id
Resource         ../keywords/kafka_es.robot
Library          Collections

*** Variables ***
# A simulated outage, from lab-healthcheck's SIMULATE_UNHEALTHY parameter (none, grpc, es or kafka)
${SIMULATE_UNHEALTHY}    none
${EMPLOYEE_TOPIC}    employee-events
${LOGS_TOPIC}        system-logs
${ACTIONS_TOPIC}     user-actions

*** Test Cases ***
TC001: Verify Kafka Connection
    [Documentation]    Verify successful connection to Kafka cluster
    [Tags]    smoke    connection    SCRUM-56    healthcheck    kafka
    IF    $SIMULATE_UNHEALTHY == 'kafka'    Fail    Simulated kafka outage (SIMULATE_UNHEALTHY=kafka)
    
    ${topics}=    List Topics
    Log    Available topics: ${topics}
    
    Should Not Be Empty    ${topics}

TC002: Create Employee Events Topic
    [Documentation]    Create Kafka topic for employee events
    [Tags]    setup    topics    SCRUM-57    kafka
    
    Create Test Topic    ${EMPLOYEE_TOPIC}    3
    
    ${partitions}=    Get Topic Partitions    ${EMPLOYEE_TOPIC}
    Should Be Equal As Numbers    ${partitions}    3

TC003: Produce Single Employee Event
    [Documentation]    Produce single employee event to Kafka
    [Tags]    produce    single    SCRUM-58    kafka
    
    ${message}=    Produce Employee Event
    ...    John Doe
    ...    30
    ...    Engineering
    ...    75000
    ...    ${EMPLOYEE_TOPIC}
    
    Dictionary Should Contain Key    ${message}    name
    Dictionary Should Contain Key    ${message}    department

TC004: Verify Message In Elasticsearch
    [Documentation]    Verify Kafka message appears in Elasticsearch via Logstash
    [Tags]    pipeline    integration    smoke    SCRUM-59    kafka    es
    
    # Produce message
    ${message}=    Produce Employee Event
    ...    Jane Smith
    ...    28
    ...    Marketing
    ...    65000
    ...    ${EMPLOYEE_TOPIC}
    
    # Wait for this test's message in Elasticsearch (its test_id)
    ${query}=    Own Messages Query
    ${es_messages}=    Wait For Kafka Messages In Elasticsearch
    ...    kafka-messages-${EMPLOYEE_TOPIC}-*    ${1}    60    ${query}
    
    # Verify message content
    ${es_msg}=    Get From List    ${es_messages}    0
    Verify Message Field    ${es_msg}    name    Jane Smith
    Verify Message Field    ${es_msg}    department    Marketing

TC005: Produce Multiple Employee Events
    [Documentation]    Produce multiple employee events and verify in Elasticsearch
    [Tags]    produce    multiple    pipeline    SCRUM-60    kafka    es
    
    # Produce 5 messages
    ${messages}=    Produce Multiple Employee Events    5    ${EMPLOYEE_TOPIC}
    
    # Verify all appear in Elasticsearch
    ${es_messages}=    Wait And Verify Message Count
    ...    ${EMPLOYEE_TOPIC}
    ...    5
    ...    60
    
    # Verify each message has required fields
    FOR    ${msg}    IN    @{es_messages}
        Verify Message Has Required Fields    ${msg}
    END

TC006: Verify Logstash Pipeline Metadata
    [Documentation]    Verify Logstash adds pipeline metadata to messages
    [Tags]    pipeline    metadata    SCRUM-61    kafka    es
    
    # Produce message
    Produce Employee Event
    ...    Bob Johnson
    ...    35
    ...    Sales
    ...    70000
    ...    ${EMPLOYEE_TOPIC}
    
    # Get from Elasticsearch
    ${es_messages}=    Verify Messages In Elasticsearch    ${EMPLOYEE_TOPIC}    1    60
    ${msg}=    Get From List    ${es_messages}    0
    
    # Verify Logstash metadata
    Verify Pipeline Processed Message    ${msg}
    
    # Verify specific pipeline fields
    Verify Message Field    ${msg}    pipeline    kafka-to-elasticsearch
    Dictionary Should Contain Key    ${msg}    kafka_partition
    Dictionary Should Contain Key    ${msg}    kafka_offset

TC007: Search By Department In Elasticsearch
    [Documentation]    Search for employees by department in Elasticsearch
    [Tags]    search    query    SCRUM-62    kafka    es
    
    # Produce employees in different departments
    Produce Employee Event    Alice A    30    Engineering    80000    ${EMPLOYEE_TOPIC}
    Produce Employee Event    Alice B    32    Engineering    85000    ${EMPLOYEE_TOPIC}
    Produce Employee Event    Bob C    28    Marketing    65000    ${EMPLOYEE_TOPIC}
    
    # Wait for messages
    Wait And Verify Message Count    ${EMPLOYEE_TOPIC}    3    60
    
    # Search by department
    ${eng_messages}=    Search Messages By Department    Engineering    ${EMPLOYEE_TOPIC}
    
    ${count}=    Get Length    ${eng_messages}
    Should Be Equal As Numbers    ${count}    2    msg=Expected 2 Engineering employees
    
    # Verify all are Engineering
    FOR    ${msg}    IN    @{eng_messages}
        Verify Message Field    ${msg}    department    Engineering
    END

TC008: Verify Salary Category Field
    [Documentation]    Verify Logstash adds salary_category field based on salary
    [Tags]    transformation    filter    SCRUM-63    kafka    es
    
    # Produce high salary employee
    Produce Employee Event    High Salary Employee    30    IT    90000    ${EMPLOYEE_TOPIC}
    
    # Produce standard salary employee
    Produce Employee Event    Standard Employee    28    HR    60000    ${EMPLOYEE_TOPIC}
    
    # Wait for messages
    ${es_messages}=    Wait And Verify Message Count    ${EMPLOYEE_TOPIC}    2    60
    
    # Find high salary employee
    ${high_salary}=    Set Variable    ${None}
    ${standard_salary}=    Set Variable    ${None}
    
    FOR    ${msg}    IN    @{es_messages}
        Run Keyword If    ${msg['salary']} > 70000    Set Test Variable    ${high_salary}    ${msg}
        Run Keyword If    ${msg['salary']} <= 70000    Set Test Variable    ${standard_salary}    ${msg}
    END
    
    # Verify salary categories
    Should Not Be Equal    ${high_salary}    ${None}
    Should Not Be Equal    ${standard_salary}    ${None}
    
    Verify Message Field    ${high_salary}    salary_category    high
    Verify Message Field    ${standard_salary}    salary_category    standard

TC009: Test Multiple Topics
    [Documentation]    Test messages from multiple Kafka topics
    [Tags]    topics    multiple    SCRUM-64    kafka    es
    
    # Create additional topics
    Create Test Topic    ${LOGS_TOPIC}    1
    Create Test Topic    ${ACTIONS_TOPIC}    1
    
    # Produce to different topics
    ${log_msg}=    Create Dictionary    level=ERROR    message=System error occurred    test_id=${TEST_ID}
    Produce Message    ${LOGS_TOPIC}    ${log_msg}
    
    ${action_msg}=    Create Dictionary    user=john    action=login    timestamp=2026-01-19    test_id=${TEST_ID}
    Produce Message    ${ACTIONS_TOPIC}    ${action_msg}
    
    # Verify in different indices
    ${log_messages}=    Verify Messages In Elasticsearch    ${LOGS_TOPIC}    1    60
    ${action_messages}=    Verify Messages In Elasticsearch    ${ACTIONS_TOPIC}    1    60
    
    Should Not Be Empty    ${log_messages}
    Should Not Be Empty    ${action_messages}

TC010: Verify Kafka Offset Tracking
    [Documentation]    Verify Kafka offset is tracked in Elasticsearch
    [Tags]    kafka    offset    SCRUM-65    es
    
    # Produce messages
    Produce Multiple Employee Events    3    ${EMPLOYEE_TOPIC}
    
    # Get from Elasticsearch
    ${es_messages}=    Wait And Verify Message Count    ${EMPLOYEE_TOPIC}    3    60
    
    # Verify each has a unique position: offsets are only unique within a partition, so check the
    # partition and offset together
    ${positions}=    Create List
    
    FOR    ${msg}    IN    @{es_messages}
        Dictionary Should Contain Key    ${msg}    kafka_partition
        Dictionary Should Contain Key    ${msg}    kafka_offset
        ${position}=    Set Variable    ${msg['kafka_partition']}:${msg['kafka_offset']}
        List Should Not Contain Value    ${positions}    ${position}
        Append To List    ${positions}    ${position}
    END

TC011: High Volume Message Test
    [Documentation]    Test pipeline with high volume of messages
    [Tags]    performance    volume    SCRUM-66    kafka    es
    
    # Produce 50 messages
    ${messages}=    Produce Multiple Employee Events    50    ${EMPLOYEE_TOPIC}
    
    # Verify all appear in Elasticsearch
    ${es_messages}=    Wait And Verify Message Count
    ...    ${EMPLOYEE_TOPIC}
    ...    50
    ...    120
    
    Log    Successfully processed 50 messages through pipeline

TC012: Verify Event Type Field
    [Documentation]    Verify Logstash adds event_type based on topic
    [Tags]    transformation    event_type    SCRUM-67    kafka    es
    
    # Produce to employee topic
    Produce Employee Event    Test User    25    QA    55000    ${EMPLOYEE_TOPIC}
    
    # Get from Elasticsearch
    ${es_messages}=    Verify Messages In Elasticsearch    ${EMPLOYEE_TOPIC}    1    60
    ${msg}=    Get From List    ${es_messages}    0
    
    # Verify event_type
    Verify Message Field    ${msg}    event_type    employee

TC013: Verify Timestamp Fields
    [Documentation]    Verify @timestamp and processed_at fields exist
    [Tags]    timestamp    metadata    SCRUM-68    kafka    es
    
    # Produce message
    Produce Employee Event    Time Test    30    IT    70000    ${EMPLOYEE_TOPIC}
    
    # Get from Elasticsearch
    ${es_messages}=    Verify Messages In Elasticsearch    ${EMPLOYEE_TOPIC}    1    60
    ${msg}=    Get From List    ${es_messages}    0
    
    # Verify timestamp fields
    Dictionary Should Contain Key    ${msg}    @timestamp
    Dictionary Should Contain Key    ${msg}    processed_at

TC014: End-to-End Pipeline Verification
    [Documentation]    Complete end-to-end pipeline test
    [Tags]    e2e    integration    SCRUM-69    kafka    es
    
    # Step 1: Create topic
    Log    Step 1: Creating topic
    Topic Should Exist    ${EMPLOYEE_TOPIC}
    
    # Step 2: Produce messages to Kafka
    Log    Step 2: Producing messages to Kafka
    ${kafka_messages}=    Produce Multiple Employee Events    10    ${EMPLOYEE_TOPIC}
    
    # Step 3: Verify in Elasticsearch (waits up to 90 s for Logstash; no fixed sleep needed)
    Log    Step 3: Verifying in Elasticsearch
    ${es_messages}=    Wait And Verify Message Count    ${EMPLOYEE_TOPIC}    10    90
    
    # Step 4: Verify data integrity
    Log    Step 4: Verifying data integrity
    FOR    ${es_msg}    IN    @{es_messages}
        Verify Message Has Required Fields    ${es_msg}
        Verify Pipeline Processed Message    ${es_msg}
    END
    
    # Step 5: Verify count in index
    Log    Step 5: Verifying message count
    ${index_pattern}=    Set Variable    kafka-messages-${EMPLOYEE_TOPIC}-*
    ${count}=    Get Message Count In Index    ${index_pattern}
    Should Be True    ${count} >= 10
    
    Log    End-to-end pipeline test completed successfully!

TC015: Verify Index Naming Pattern
    [Documentation]    Verify Elasticsearch indices follow expected naming pattern
    [Tags]    index    naming    SCRUM-70    kafka    es
    
    # Produce message
    Produce Employee Event    Index Test    30    Dev    70000    ${EMPLOYEE_TOPIC}
    
    # Wait for processing
    ${es_messages}=    Verify Messages In Elasticsearch    ${EMPLOYEE_TOPIC}    1    60
    
    # Verify index pattern includes topic and date
    # Index should be: kafka-messages-employee-events-YYYY.MM.dd
    ${index_pattern}=    Set Variable    kafka-messages-${EMPLOYEE_TOPIC}-*
    ${count}=    Get Message Count In Index    ${index_pattern}
    
    Should Be True    ${count} > 0
    
    Log    Index naming pattern verified

TC016: Plain Text Connection Is Refused
    [Documentation]    Kafka only speaks TLS: a client without encryption gets no answer
    [Tags]    SCRUM-113    security    tls    kafka
    Kafka Connection Should Be Refused    plain text

TC017: Connection Without Client Certificate Is Refused
    [Documentation]    TLS alone is not enough: the broker requires a client certificate from the lab CA
    [Tags]    SCRUM-114    security    tls    authentication    kafka
    Kafka Connection Should Be Refused    no client certificate

TC018: Client Certificate From Another CA Is Refused
    [Documentation]    A client certificate the lab CA did not sign is refused
    [Tags]    SCRUM-115    security    tls    authentication    kafka
    Kafka Connection Should Be Refused    untrusted client certificate

TC019: Consumer Certificate Cannot Write To The Topics
    [Documentation]    Permissions per certificate: the Java consumer's certificate may read the topics, not write them
    [Tags]    SCRUM-116    security    authorization    kafka
    Kafka Operation Should Be Denied    consumer certificate writes

TC020: gRPC Service Certificate Cannot Read
    [Documentation]    The gRPC service's certificate may only write its own topic, not read it
    [Tags]    SCRUM-117    security    authorization    kafka
    Kafka Operation Should Be Denied    grpc service certificate reads

TC021: Tests Cannot Write The gRPC Service Topic
    [Documentation]    Only the gRPC service writes grpc-employee-events: the tests' certificate is denied
    [Tags]    SCRUM-118    security    authorization    kafka
    Kafka Operation Should Be Denied    tests write the grpc service topic

TC022: Tampered Message Goes To The Dead Letter Topic
    [Documentation]    A message changed after it was signed fails the HMAC check: dead-letter topic, not Elasticsearch
    [Tags]    SCRUM-120    security    hmac    kafka    es
    Message With Signature Problem Should Be Dead Lettered    tampered    bad-signature

TC023: Unsigned Message Goes To The Dead Letter Topic
    [Documentation]    A message without signature headers is rejected
    [Tags]    SCRUM-121    security    hmac    kafka    es
    Message With Signature Problem Should Be Dead Lettered    unsigned    unsigned

TC024: Message Signed With Another Secret Goes To The Dead Letter Topic
    [Documentation]    A signature made with a secret other than the lab's is rejected
    [Tags]    SCRUM-122    security    hmac    kafka    es
    Message With Signature Problem Should Be Dead Lettered    wrong secret    bad-signature

TC025: Old Signed Message Goes To The Dead Letter Topic
    [Documentation]    A correctly signed message made 10 minutes ago (a replay) is older than the 5 minutes allowed
    [Tags]    SCRUM-123    security    hmac    kafka    es
    Message With Signature Problem Should Be Dead Lettered    expired    expired
