*** Settings ***
Documentation    Kafka-Elasticsearch Integration Keywords
...              Reusable keywords for testing Kafka to Elasticsearch pipeline
Library          ../libraries/KafkaLibrary.py
Library          ../libraries/ElasticsearchVerificationLibrary.py
Library          Collections

*** Variables ***
${KAFKA_HOST}       localhost:9092
${ES_HOST}          localhost
${ES_PORT}          9200

*** Keywords ***
Use Own Test Id
    [Documentation]    Gives the test its own id (e.g. tc007-3f9a1c2e), sent in every message it produces as
    ...                test_id. Searches filter on it, so tests can run in parallel (Pabot) without seeing,
    ...                counting or deleting each other's messages. Set as the suite's Test Setup.
    ${test_id}=    Evaluate    $TEST_NAME.split(':')[0].strip().lower() + '-' + __import__('uuid').uuid4().hex[:8]
    Set Test Variable    ${TEST_ID}    ${test_id}

Own Messages Query
    [Documentation]    An Elasticsearch query for the messages this test produced (its test_id)
    ${query}=    Evaluate    {"query": {"term": {"test_id.keyword": $TEST_ID}}}
    RETURN    ${query}

Message With Signature Problem Should Be Dead Lettered
    [Documentation]    Produces a message with this signature problem and checks the Java consumer copied it to the
    ...                dead-letter topic with the expected reason, and did not index it in Elasticsearch.
    [Arguments]    ${problem}    ${expected_reason}    ${topic}=employee-events
    ${message}=    Create Dictionary    name=Mallory    department=Security    event_type=employee_update
    ...    test_id=${TEST_ID}
    Produce Message With Signature Problem    ${topic}    ${message}    ${problem}
    ${dead}=    Wait For Dead Letter Message    ${TEST_ID}    60
    Should Be Equal    ${dead}[reason]    ${expected_reason}
    Should Be Equal    ${dead}[original_topic]    ${topic}
    ${query}=    Own Messages Query
    ${indexed}=    Search Kafka Messages    kafka-messages-${topic}-*    ${query}
    Should Be Empty    ${indexed}    The rejected message was indexed in Elasticsearch

Setup Kafka ES Pipeline
    [Documentation]    Setup connections to Kafka and Elasticsearch.
    ...                With "--skip es" (Elasticsearch failed its health check) the tests tagged es are skipped,
    ...                so only Kafka is connected: the Kafka-only tests still run.
    Connect To Kafka    ${KAFKA_HOST}
    IF    'es' not in $OPTIONS.skip
        Connect To Elasticsearch    ${ES_HOST}    ${ES_PORT}
    ELSE
        Log    Elasticsearch skipped (--skip es): not connected
    END

Teardown Kafka ES Pipeline
    [Documentation]    Cleanup connections
    Disconnect From Kafka
    Disconnect From Elasticsearch

Create Test Topic
    [Documentation]    Create a test topic for testing
    [Arguments]    ${topic_name}    ${partitions}=1
    
    Create Topic    ${topic_name}    ${partitions}    1
    Topic Should Exist    ${topic_name}

Produce Employee Event
    [Documentation]    Produce an employee event message to Kafka
    [Arguments]    ${name}    ${age}    ${department}    ${salary}    ${topic}=employee-events
    
    ${message}=    Create Dictionary
    ...    name=${name}
    ...    age=${age}
    ...    department=${department}
    ...    salary=${salary}
    ...    event_type=employee_update
    ...    timestamp=${EMPTY}
    ...    test_id=${TEST_ID}
    
    ${result}=    Produce Message    ${topic}    ${message}
    Log    Produced message to partition ${result['partition']}, offset ${result['offset']}
    
    RETURN    ${message}

Produce Multiple Employee Events
    [Documentation]    Produce multiple employee events
    [Arguments]    ${count}    ${topic}=employee-events
    
    ${messages}=    Create List
    
    FOR    ${i}    IN RANGE    ${count}
        ${name}=    Set Variable    Employee ${i+1}
        ${age}=    Evaluate    25 + ${i}
        ${dept}=    Set Variable    Engineering
        ${salary}=    Evaluate    60000 + (${i} * 5000)
        
        ${message}=    Create Dictionary
        ...    name=${name}
        ...    age=${age}
        ...    department=${dept}
        ...    salary=${salary}
        ...    test_id=${TEST_ID}
        
        Append To List    ${messages}    ${message}
    END
    
    ${produced}=    Produce Multiple Messages    ${topic}    ${messages}
    Log    Produced ${produced} messages
    
    RETURN    ${messages}

Verify Messages In Elasticsearch
    [Documentation]    Waits until this test's messages (its test_id) are in Elasticsearch; returns them
    [Arguments]    ${topic}    ${expected_count}    ${timeout}=60
    ${index_pattern}=    Set Variable    kafka-messages-${topic}-*
    ${query}=    Own Messages Query
    ${messages}=    Wait For Kafka Messages In Elasticsearch
    ...    ${index_pattern}
    ...    ${expected_count}
    ...    ${timeout}
    ...    ${query}
    RETURN    ${messages}

Verify Employee In Elasticsearch
    [Documentation]    Verify specific employee data in Elasticsearch
    [Arguments]    ${employee_name}    ${topic}=employee-events
    
    ${index_pattern}=    Set Variable    kafka-messages-${topic}-*
    
    ${query}=    Evaluate    {"query": {"match": {"name": $employee_name}}}
    
    ${messages}=    Search Kafka Messages    ${index_pattern}    ${query}    10
    
    Should Not Be Empty    ${messages}    msg=Employee ${employee_name} not found in Elasticsearch
    
    RETURN    ${messages}[0]

Verify Pipeline Processed Message
    [Documentation]    Verify the Java consumer processed the message (added its pipeline fields)
    [Arguments]    ${message}
    
    # Check required pipeline fields
    Verify Message Field    ${message}    processed_at
    Verify Message Field    ${message}    pipeline    kafka-to-elasticsearch
    Verify Message Field    ${message}    kafka_partition
    Verify Message Field    ${message}    kafka_offset

Wait And Verify Message Count
    [Documentation]    Waits for this test's messages, then checks there are exactly that many (no duplicates)
    [Arguments]    ${topic}    ${expected_count}    ${timeout}=60
    ${messages}=    Verify Messages In Elasticsearch    ${topic}    ${expected_count}    ${timeout}
    # The wait returns at most the expected number: count again with room for extras
    ${query}=    Own Messages Query
    ${all}=    Search Kafka Messages    kafka-messages-${topic}-*    ${query}    ${{int($expected_count) + 10}}
    ${actual_count}=    Get Length    ${all}
    Should Be Equal As Numbers    ${actual_count}    ${expected_count}
    ...    msg=Expected ${expected_count} messages, found ${actual_count}
    RETURN    ${messages}

Verify Message Has Required Fields
    [Documentation]    Verify message has all required employee fields
    [Arguments]    ${message}
    
    @{required_fields}=    Create List    name    age    department    salary
    
    FOR    ${field}    IN    @{required_fields}
        Verify Message Field    ${message}    ${field}
    END

Search Messages By Department
    [Documentation]    Search for employees by department in Elasticsearch
    [Arguments]    ${department}    ${topic}=employee-events
    
    ${index_pattern}=    Set Variable    kafka-messages-${topic}-*
    
    # Only this test's messages (its test_id)
    ${query}=    Evaluate    {"query": {"bool": {"filter": [{"match": {"department": $department}}, {"term": {"test_id.keyword": $TEST_ID}}]}}}
    
    ${messages}=    Search Kafka Messages    ${index_pattern}    ${query}    100
    
    Log    Found ${{len($messages)}} employees in ${department} department
    
    RETURN    ${messages}
