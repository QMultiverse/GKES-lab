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
        
        Append To List    ${messages}    ${message}
    END
    
    ${produced}=    Produce Multiple Messages    ${topic}    ${messages}
    Log    Produced ${produced} messages
    
    RETURN    ${messages}

Verify Messages In Elasticsearch
    [Documentation]    Verify that Kafka messages appear in Elasticsearch
    [Arguments]    ${topic}    ${expected_count}    ${timeout}=60
    
    ${index_pattern}=    Set Variable    kafka-messages-${topic}-*
    
    ${messages}=    Wait For Kafka Messages In Elasticsearch
    ...    ${index_pattern}
    ...    ${expected_count}
    ...    ${timeout}
    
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
    [Documentation]    Verify message was processed through Logstash pipeline
    [Arguments]    ${message}
    
    # Check required pipeline fields
    Verify Message Field    ${message}    processed_at
    Verify Message Field    ${message}    pipeline    kafka-to-elasticsearch
    Verify Message Field    ${message}    kafka_partition
    Verify Message Field    ${message}    kafka_offset

Cleanup Test Data
    [Documentation]    Clean up test indices
    [Arguments]    ${topic}
    
    ${index_pattern}=    Set Variable    kafka-messages-${topic}-*
    Delete Kafka Index    ${index_pattern}
    Log    Cleaned up indices: ${index_pattern}

Wait And Verify Message Count
    [Documentation]    Wait for specific count of messages in ES
    [Arguments]    ${topic}    ${expected_count}    ${timeout}=60
    
    ${messages}=    Verify Messages In Elasticsearch    ${topic}    ${expected_count}    ${timeout}
    ${actual_count}=    Get Length    ${messages}
    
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
    
    ${query}=    Evaluate    {"query": {"match": {"department": $department}}}
    
    ${messages}=    Search Kafka Messages    ${index_pattern}    ${query}    100
    
    Log    Found ${{len($messages)}} employees in ${department} department
    
    RETURN    ${messages}
