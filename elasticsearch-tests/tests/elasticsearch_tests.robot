*** Settings ***
Documentation    Elasticsearch Integration Tests
...              Test suite for validating Elasticsearch operations including
...              data ingestion, retrieval, and querying using pandas
Suite Setup      Setup Elasticsearch Connection
Suite Teardown   Teardown Elasticsearch Connection
# Each test works in its own index, so tests can run in parallel (Pabot) without touching each other's data
Test Setup       Use Own Test Index
Test Teardown    Cleanup Test Index    ${TEST_INDEX}
Resource         ../keywords/es.robot
Library          Collections

*** Variables ***
# A simulated outage, from lab-healthcheck's SIMULATE_UNHEALTHY parameter (none, grpc, es or kafka)
${SIMULATE_UNHEALTHY}    none
${TEST_INDEX}              test-employee-index
${CSV_FILE}                ${CURDIR}/../resources/sample_employees.csv
@{EXPECTED_COLUMNS}        name    age    email    department    salary

*** Test Cases ***
TC001: Verify Elasticsearch Connection
    [Documentation]    Verify that we can successfully connect to Elasticsearch
    [Tags]    smoke    connection    SCRUM-42    healthcheck    es
    IF    $SIMULATE_UNHEALTHY == 'es'    Fail    Simulated es outage (SIMULATE_UNHEALTHY=es)
    
    # Index Exists calls the cluster, so it proves the connection even on a fresh Elasticsearch
    ${exists}=    Index Exists    ${TEST_INDEX}
    ${count}=    IF    ${exists}    Get Document Count    ${TEST_INDEX}    ELSE    Set Variable    ${0}
    Log    Current document count: ${count}

TC002: Ingest Sample Data Using DataFrame
    [Documentation]    Create sample DataFrame and ingest into Elasticsearch
    [Tags]    ingestion    dataframe    SCRUM-43    es
    
    # Cleanup any existing test data
    Cleanup Test Index    ${TEST_INDEX}
    
    # Create and ingest sample data
    ${count}=    Create Test Index With Sample Data    ${TEST_INDEX}
    
    # Verify ingestion
    Should Be Equal As Numbers    ${count}    5
    Verify Index Contains Expected Records    ${TEST_INDEX}    5
    
    Log    Successfully ingested ${count} records from DataFrame

TC003: Ingest Data From CSV File
    [Documentation]    Load employee data from CSV and ingest into Elasticsearch
    [Tags]    ingestion    csv    SCRUM-44    es
    
    # Cleanup and setup
    Cleanup Test Index    ${TEST_INDEX}
    
    # Ingest from CSV
    ${count}=    Ingest CSV Data Into Index    ${CSV_FILE}    ${TEST_INDEX}
    
    # Verify
    Should Be Equal As Numbers    ${count}    10
    Verify Index Contains Expected Records    ${TEST_INDEX}    10
    
    Log    Successfully ingested ${count} records from CSV file

TC004: Retrieve All Records And Validate Structure
    [Documentation]    Retrieve all records from index and verify DataFrame structure
    [Tags]    retrieval    validation    SCRUM-45    es
    [Setup]    Run Keywords
    ...    Use Own Test Index
    ...    AND    Cleanup Test Index    ${TEST_INDEX}
    ...    AND    Create Test Index With Sample Data    ${TEST_INDEX}
    
    # Retrieve data
    ${df}=    Retrieve And Validate Data    ${TEST_INDEX}    ${EXPECTED_COLUMNS}
    
    # Verify DataFrame structure
    DataFrame Should Contain Rows    ${df}    5
    
    # Verify each expected column exists
    FOR    ${column}    IN    @{EXPECTED_COLUMNS}
        DataFrame Should Contain Column    ${df}    ${column}
    END
    
    Log    Successfully retrieved and validated data structure

TC005: Query Records By Department
    [Documentation]    Search for employees in Engineering department
    [Tags]    query    search    SCRUM-46    es
    [Setup]    Run Keywords
    ...    Use Own Test Index
    ...    AND    Cleanup Test Index    ${TEST_INDEX}
    ...    AND    Ingest CSV Data Into Index    ${CSV_FILE}    ${TEST_INDEX}
    
    # Search for Engineering department
    ${df}=    Search Records By Department    ${TEST_INDEX}    Engineering
    
    # Verify results
    ${row_count}=    Evaluate    len($df)
    Should Be True    ${row_count} > 0    message=No Engineering employees found
    
    # Get all department values to verify
    ${departments}=    Get DataFrame Column Values    ${df}    department
    
    # All results should be from Engineering department
    FOR    ${dept}    IN    @{departments}
        Should Be Equal    ${dept}    Engineering
    END
    
    Log    Found ${row_count} employees in Engineering department

TC006: Verify Data Integrity After Retrieval
    [Documentation]    Ensure data retrieved matches data ingested
    [Tags]    validation    integrity    SCRUM-47    es
    [Setup]    Run Keywords
    ...    Use Own Test Index
    ...    AND    Cleanup Test Index    ${TEST_INDEX}
    ...    AND    Ingest CSV Data Into Index    ${CSV_FILE}    ${TEST_INDEX}
    
    # Retrieve all records
    ${df}=    Retrieve All Records    ${TEST_INDEX}
    
    # Verify row count matches CSV
    DataFrame Should Contain Rows    ${df}    10
    
    # Verify all expected columns exist
    DataFrame Should Contain Column    ${df}    name
    DataFrame Should Contain Column    ${df}    age
    DataFrame Should Contain Column    ${df}    email
    DataFrame Should Contain Column    ${df}    department
    DataFrame Should Contain Column    ${df}    salary
    DataFrame Should Contain Column    ${df}    hire_date
    
    # Get unique departments
    ${unique_depts}=    Get All Unique Values From Column    ${df}    department
    
    # Verify we have multiple departments
    ${dept_count}=    Get Length    ${unique_depts}
    Should Be True    ${dept_count} >= 4    message=Expected at least 4 departments
    
    Log    Data integrity verified: ${dept_count} unique departments found

TC007: Verify DataFrame Column Values
    [Documentation]    Test retrieving specific column values from DataFrame
    [Tags]    dataframe    columns    SCRUM-48    es
    [Setup]    Run Keywords
    ...    Use Own Test Index
    ...    AND    Cleanup Test Index    ${TEST_INDEX}
    ...    AND    Create Test Index With Sample Data    ${TEST_INDEX}
    
    # Retrieve data
    ${df}=    Retrieve All Records    ${TEST_INDEX}
    
    # Get name column values
    ${names}=    Get DataFrame Column Values    ${df}    name
    
    # Verify we got 5 names
    ${name_count}=    Get Length    ${names}
    Should Be Equal As Numbers    ${name_count}    5
    
    # Verify specific names exist
    Should Contain    ${names}    John Doe
    Should Contain    ${names}    Jane Smith
    
    Log    Successfully retrieved column values: ${names}

TC008: Test Index Existence Check
    [Documentation]    Verify index existence checking functionality
    [Tags]    utility    validation    SCRUM-49    es
    
    # Test with existing index
    Cleanup Test Index    ${TEST_INDEX}
    ${count}=    Create Test Index With Sample Data    ${TEST_INDEX}
    
    ${exists}=    Index Exists    ${TEST_INDEX}
    Should Be True    ${exists}    message=Index should exist after creation
    
    # Test with non-existent index (a name robot-tests may look at: other names are forbidden, 403)
    ${random_index}=    Set Variable    test-employee-index-non-existent-12345
    ${exists}=    Index Exists    ${random_index}
    Should Not Be True    ${exists}    message=Random index should not exist

TC009: Comprehensive End-to-End Test
    [Documentation]    Complete workflow: cleanup, ingest, retrieve, query, validate
    [Tags]    e2e    comprehensive    SCRUM-50    es
    
    # Step 1: Cleanup
    Log    Step 1: Cleaning up test index
    Cleanup Test Index    ${TEST_INDEX}
    
    # Step 2: Ingest CSV data
    Log    Step 2: Ingesting data from CSV
    ${ingested_count}=    Ingest CSV Data Into Index    ${CSV_FILE}    ${TEST_INDEX}
    Should Be Equal As Numbers    ${ingested_count}    10
    
    # Step 3: Verify document count
    Log    Step 3: Verifying document count
    Verify Index Contains Expected Records    ${TEST_INDEX}    10
    
    # Step 4: Retrieve and validate structure
    Log    Step 4: Retrieving and validating data
    ${df}=    Retrieve And Validate Data    ${TEST_INDEX}    ${EXPECTED_COLUMNS}
    
    # Step 5: Query by department
    Log    Step 5: Querying by department
    ${eng_df}=    Search Records By Department    ${TEST_INDEX}    Engineering
    ${eng_count}=    Evaluate    len($eng_df)
    Should Be True    ${eng_count} > 0
    
    # Step 6: Validate unique departments
    Log    Step 6: Validating unique values
    ${unique_depts}=    Get All Unique Values From Column    ${df}    department
    ${dept_count}=    Get Length    ${unique_depts}
    Should Be True    ${dept_count} >= 4
    
    Log    End-to-End test completed successfully!

TC010: Performance Test - Multiple Ingestions
    [Documentation]    Test multiple data ingestions and retrievals
    [Tags]    performance    stress    SCRUM-51    es
    
    Cleanup Test Index    ${TEST_INDEX}
    
    # Ingest same data multiple times
    FOR    ${i}    IN RANGE    3
        ${df}=    Create Sample DataFrame
        ${count}=    Ingest Data From DataFrame    ${df}    ${TEST_INDEX}
        Should Be Equal As Numbers    ${count}    5
        Log    Iteration ${i+1}: Ingested ${count} records
    END
    
    # Verify total count (3 iterations × 5 records = 15)
    ${total_count}=    Get Document Count    ${TEST_INDEX}
    Should Be Equal As Numbers    ${total_count}    15
    
    # Retrieve all and verify
    ${df}=    Retrieve All Records    ${TEST_INDEX}
    DataFrame Should Contain Rows    ${df}    15
    
    Log    Performance test completed: ${total_count} total records

TC011: Plain HTTP Is Refused
    [Documentation]    Elasticsearch only speaks HTTPS: a plain http:// request does not get through
    [Tags]    SCRUM-105    security    tls    es
    Elasticsearch Request Should Be Refused    plain http    ${ES_HOST}    ${ES_PORT}

TC012: Request Without Credentials Is Refused
    [Documentation]    Every request needs a username and password: without them Elasticsearch answers 401
    [Tags]    SCRUM-106    security    authentication    es
    Elasticsearch Request Should Be Refused    no credentials    ${ES_HOST}    ${ES_PORT}

TC013: Wrong Password Is Refused
    [Documentation]    The robot-tests user with a wrong password gets 401
    [Tags]    SCRUM-107    security    authentication    es
    Elasticsearch Request Should Be Refused    wrong password    ${ES_HOST}    ${ES_PORT}

TC014: Server Certificate From Another CA Is Not Trusted
    [Documentation]    The client checks Elasticsearch's certificate: signed by another CA, the connection fails
    [Tags]    SCRUM-108    security    tls    es
    Elasticsearch Request Should Be Refused    untrusted server certificate    ${ES_HOST}    ${ES_PORT}

TC015: Tests User Cannot Write The Consumer's Indexes
    [Documentation]    robot-tests may only read kafka-messages-*: writing there is forbidden (403)
    [Tags]    SCRUM-109    security    authorization    es
    Elasticsearch Request Should Be Refused    write to the consumer index    ${ES_HOST}    ${ES_PORT}

TC016: Tests User Cannot Delete The Consumer's Indexes
    [Documentation]    robot-tests may not delete kafka-messages-* indexes (403)
    [Tags]    SCRUM-110    security    authorization    es
    Elasticsearch Request Should Be Refused    delete the consumer index    ${ES_HOST}    ${ES_PORT}

*** Keywords ***
Use Own Test Index
    [Documentation]    Sets ${TEST_INDEX} to this test's own index, e.g. test-employee-index-tc004, so tests
    ...                running in parallel never delete, fill or count each other's data.
    ${test_id}=    Evaluate    $TEST_NAME.split(':')[0].strip().lower()
    Set Test Variable    ${TEST_INDEX}    test-employee-index-${test_id}
