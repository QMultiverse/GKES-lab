*** Settings ***
Documentation    Elasticsearch Keywords
...              This resource file contains reusable keywords for Elasticsearch operations
Library          ../libraries/ElasticsearchLibrary.py

*** Variables ***
${ES_HOST}       localhost
${ES_PORT}       9200

*** Keywords ***
Setup Elasticsearch Connection
    [Documentation]    Establish connection to Elasticsearch and verify connectivity
    Connect To Elasticsearch    ${ES_HOST}    ${ES_PORT}

Teardown Elasticsearch Connection
    [Documentation]    Disconnect from Elasticsearch
    Disconnect From Elasticsearch

Create Test Index With Sample Data
    [Documentation]    Create a test index and populate it with sample data
    [Arguments]    ${index_name}
    
    ${df}=    Create Sample DataFrame
    ${count}=    Ingest Data From DataFrame    ${df}    ${index_name}
    Log    Ingested ${count} records into ${index_name}
    RETURN    ${count}

Ingest CSV Data Into Index
    [Documentation]    Load data from CSV file and ingest into Elasticsearch index
    [Arguments]    ${csv_file}    ${index_name}
    
    ${count}=    Ingest Data From CSV    ${csv_file}    ${index_name}
    Should Be True    ${count} > 0    message=No records were ingested from CSV
    RETURN    ${count}

Verify Index Contains Expected Records
    [Documentation]    Verify that index contains the expected number of documents
    [Arguments]    ${index_name}    ${expected_count}
    
    ${actual_count}=    Get Document Count    ${index_name}
    Should Be Equal As Numbers    ${actual_count}    ${expected_count}
    ...    msg=Index ${index_name} contains ${actual_count} documents, expected ${expected_count}

Retrieve And Validate Data
    [Documentation]    Retrieve all records from index and validate data integrity
    [Arguments]    ${index_name}    ${expected_columns}
    
    ${df}=    Retrieve All Records    ${index_name}
    
    # Verify DataFrame is not empty
    ${row_count}=    Evaluate    len($df)
    Should Be True    ${row_count} > 0    message=Retrieved DataFrame is empty
    
    # Verify all expected columns exist
    FOR    ${column}    IN    @{expected_columns}
        DataFrame Should Contain Column    ${df}    ${column}
    END
    
    RETURN    ${df}

Search Records By Department
    [Documentation]    Search for records matching a specific department
    [Arguments]    ${index_name}    ${department_name}
    
    ${query}=    Evaluate    {"query": {"match": {"department": $department_name}}, "size": 1000}
    
    ${df}=    Retrieve Records With Query    ${index_name}    ${query}
    RETURN    ${df}

Cleanup Test Index
    [Documentation]    Delete a test index if it exists
    [Arguments]    ${index_name}
    
    ${exists}=    Index Exists    ${index_name}
    Run Keyword If    ${exists}    Delete Index    ${index_name}
    Log    Cleaned up index: ${index_name}

Verify DataFrame Structure
    [Documentation]    Verify DataFrame has expected structure (rows and columns)
    [Arguments]    ${dataframe}    ${expected_rows}    ${expected_columns}
    
    # Verify row count
    DataFrame Should Contain Rows    ${dataframe}    ${expected_rows}
    
    # Verify columns
    FOR    ${column}    IN    @{expected_columns}
        DataFrame Should Contain Column    ${dataframe}    ${column}
    END

Get All Unique Values From Column
    [Documentation]    Get all unique values from a specific column in retrieved data
    [Arguments]    ${dataframe}    ${column_name}
    
    ${values}=    Get DataFrame Column Values    ${dataframe}    ${column_name}
    ${unique_values}=    Evaluate    list(set($values))
    
    Log    Found ${{len($unique_values)}} unique values in column ${column_name}
    RETURN    ${unique_values}

Wait For Index To Be Ready
    [Documentation]    Wait for index to be created and ready for queries
    [Arguments]    ${index_name}    ${timeout}=30s
    
    Wait Until Keyword Succeeds    ${timeout}    2s
    ...    Index Exists    ${index_name}
