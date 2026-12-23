*** Settings ***
Documentation    gRPC Employee Service Keywords
...              Reusable keywords for gRPC Employee Service testing
Library          ../client/GrpcEmployeeLibrary.py

*** Variables ***
${GRPC_HOST}    localhost
${GRPC_PORT}    50051

*** Keywords ***
Setup GRPC Connection
    [Documentation]    Establish connection to gRPC server and verify connectivity
    Connect To GRPC Server    ${GRPC_HOST}    ${GRPC_PORT}

Teardown GRPC Connection
    [Documentation]    Disconnect from gRPC server
    Disconnect From GRPC Server

Verify Employee Exists
    [Documentation]    Verify that an employee with given ID exists
    [Arguments]    ${employee_id}
    
    ${employee}=    Get Employee By ID    ${employee_id}
    Should Not Be Empty    ${employee}
    RETURN    ${employee}

Verify Employee Has Name
    [Documentation]    Verify employee has specific name
    [Arguments]    ${employee}    ${expected_name}
    
    Employee Should Have Field    ${employee}    name    ${expected_name}

Verify Employee Has Department
    [Documentation]    Verify employee has specific department
    [Arguments]    ${employee}    ${expected_department}
    
    Employee Should Have Field    ${employee}    department    ${expected_department}

Create Test Employee
    [Documentation]    Create a test employee and return the employee data
    [Arguments]    ${name}=${None}    ${department}=QA
    
    ${name}=    Set Variable If    '${name}' == 'None'    Test Employee    ${name}
    ${email}=    Set Variable    test.${name.replace(' ', '.')}@company.com
    
    ${employee}=    Create Employee    
    ...    ${name}    
    ...    ${email}    
    ...    ${department}    
    ...    25    
    ...    55000
    
    Log    Created test employee: ${employee['id']} - ${employee['name']}
    RETURN    ${employee}

Search And Verify Department
    [Documentation]    Search for employees in a department and verify count
    [Arguments]    ${department}    ${minimum_count}=1
    
    ${employees}=    Search Employees By Department    ${department}
    ${count}=    Get Length    ${employees}
    
    Should Be True    ${count} >= ${minimum_count}
    ...    msg=Expected at least ${minimum_count} employees in ${department}, found ${count}
    
    RETURN    ${employees}

Verify All Employees Have Same Department
    [Documentation]    Verify all employees in list have the same department
    [Arguments]    ${employees}    ${expected_department}
    
    FOR    ${employee}    IN    @{employees}
        Employee Should Have Field    ${employee}    department    ${expected_department}
    END

Get Employee Field Value
    [Documentation]    Extract a specific field value from employee
    [Arguments]    ${employee}    ${field_name}
    
    ${value}=    Get From Dictionary    ${employee}    ${field_name}
    RETURN    ${value}

Wait For Employee Count
    [Documentation]    Wait until employee count reaches expected value
    [Arguments]    ${expected_count}    ${timeout}=10s
    
    Wait Until Keyword Succeeds    ${timeout}    1s
    ...    Verify Employee Count    ${expected_count}

Verify Employee Count
    [Documentation]    Verify total employee count
    [Arguments]    ${expected_count}
    
    ${actual_count}=    Get Employee Count
    Should Be Equal As Numbers    ${actual_count}    ${expected_count}
    ...    msg=Expected ${expected_count} employees, found ${actual_count}
