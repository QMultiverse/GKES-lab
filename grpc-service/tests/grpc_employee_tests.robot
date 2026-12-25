*** Settings ***
Documentation    gRPC Employee Service Tests
...              Test suite for validating gRPC Employee Service operations
Suite Setup      Setup GRPC Connection
Suite Teardown   Teardown GRPC Connection
Resource         ../keywords/grpc.robot
Library          Collections

*** Variables ***
# A simulated outage, from lab-healthcheck's SIMULATE_UNHEALTHY parameter (none, grpc, es or kafka)
${SIMULATE_UNHEALTHY}    none

*** Test Cases ***
TC001: Verify GRPC Server Connection
    [Documentation]    Verify that we can successfully connect to gRPC server
    [Tags]    SCRUM-20    smoke    connection    healthcheck    grpc
    IF    $SIMULATE_UNHEALTHY == 'grpc'    Fail    Simulated grpc outage (SIMULATE_UNHEALTHY=grpc)
    
    ${count}=    Get Employee Count
    Should Be True    ${count} >= 5    msg=Expected at least 5 employees
    Log    Successfully connected - ${count} employees found

TC002: Get Employee By ID
    [Documentation]    Retrieve a specific employee by ID and verify data
    [Tags]    SCRUM-21    retrieval    smoke    grpc
    
    ${employee}=    Get Employee By ID    1
    
    # Verify employee data
    Employee Should Have Field    ${employee}    id    1
    Employee Should Have Field    ${employee}    name    John Doe
    Employee Should Have Field    ${employee}    department    Engineering
    
    Log    Retrieved employee: ${employee}

TC003: Get All Employees
    [Documentation]    Retrieve all employees and validate response
    [Tags]    SCRUM-22    retrieval    list    grpc
    
    ${employees}=    Get All Employees
    
    # Verify we got employees
    ${count}=    Get Length    ${employees}
    Should Be True    ${count} >= 5    msg=Expected at least 5 employees
    
    # Verify each employee has required fields
    FOR    ${employee}    IN    @{employees}
        Dictionary Should Contain Key    ${employee}    id
        Dictionary Should Contain Key    ${employee}    name
        Dictionary Should Contain Key    ${employee}    email
        Dictionary Should Contain Key    ${employee}    department
    END
    
    Log    Retrieved ${count} employees successfully

TC004: Create New Employee
    [Documentation]    Create a new employee via gRPC and verify creation
    [Tags]    SCRUM-23    creation    modification    grpc
    
    # Create new employee
    ${new_employee}=    Create Employee
    ...    David Miller
    ...    david.miller@company.com
    ...    Finance
    ...    28
    ...    68000
    
    # Verify creation
    Employee Should Have Field    ${new_employee}    name    David Miller
    Employee Should Have Field    ${new_employee}    department    Finance
    
    # Verify it can be read back. Not the total count: tests running in parallel create and delete too
    ${read_back}=    Get Employee By ID    ${new_employee['id']}
    Employee Should Have Field    ${read_back}    email    david.miller@company.com
    
    Log    Created employee ID: ${new_employee['id']}

TC005: Update Employee
    [Documentation]    Update an existing employee and verify changes
    [Tags]    SCRUM-24    modification    update    grpc
    
    # Get original employee
    ${original}=    Get Employee By ID    2
    
    # Update employee
    ${updated}=    Update Employee
    ...    2
    ...    Jane Smith Updated
    ...    jane.updated@company.com
    ...    Marketing
    ...    29
    ...    70000
    
    # Verify update
    Employee Should Have Field    ${updated}    id    2
    Employee Should Have Field    ${updated}    name    Jane Smith Updated
    Employee Should Have Field    ${updated}    email    jane.updated@company.com
    
    Log    Updated employee successfully

TC006: Delete Employee
    [Documentation]    Delete an employee and verify deletion
    [Tags]    SCRUM-25    deletion    modification    grpc
    
    # Create a test employee to delete
    ${test_emp}=    Create Test Employee    Delete Me
    ${emp_id}=    Get From Dictionary    ${test_emp}    id
    
    # Delete employee
    ${result}=    Delete Employee    ${emp_id}
    
    # Verify deletion
    Dictionary Should Contain Key    ${result}    success
    Should Be True    ${result['success']}
    
    # Verify it is gone. Not the total count: tests running in parallel create and delete too
    Run Keyword And Expect Error    *NOT_FOUND*    Get Employee By ID    ${emp_id}
    
    Log    Deleted employee ID ${emp_id}

TC007: Search By Department
    [Documentation]    Search for employees in a specific department
    [Tags]    SCRUM-26    search    query    grpc
    
    # Search for Engineering employees
    ${eng_employees}=    Search Employees By Department    Engineering
    
    # Verify results
    ${count}=    Get Length    ${eng_employees}
    Should Be True    ${count} >= 2    msg=Expected at least 2 Engineering employees
    
    # Verify all are from Engineering
    Verify All Employees Have Same Department    ${eng_employees}    Engineering
    
    Log    Found ${count} Engineering employees

TC008: Search Multiple Departments
    [Documentation]    Search employees across different departments
    [Tags]    SCRUM-27    search    query    grpc
    
    # Search each department
    ${eng_emps}=    Search Employees By Department    Engineering
    ${marketing_emps}=    Search Employees By Department    Marketing
    ${sales_emps}=    Search Employees By Department    Sales
    
    # Verify each has employees
    ${eng_count}=    Get Length    ${eng_emps}
    ${mkt_count}=    Get Length    ${marketing_emps}
    ${sales_count}=    Get Length    ${sales_emps}
    
    Should Be True    ${eng_count} > 0
    Should Be True    ${mkt_count} > 0
    Should Be True    ${sales_count} > 0
    
    Log    Engineering: ${eng_count}, Marketing: ${mkt_count}, Sales: ${sales_count}

TC009: Server Streaming
    [Documentation]    Test server streaming by retrieving all employees
    [Tags]    SCRUM-28    streaming    advanced    grpc
    
    # Stream all employees
    ${streamed_employees}=    Stream All Employees
    
    # Verify we received employees
    ${count}=    Get Length    ${streamed_employees}
    Should Be True    ${count} >= 5
    
    # Verify data structure
    FOR    ${employee}    IN    @{streamed_employees}
        Dictionary Should Contain Key    ${employee}    id
        Dictionary Should Contain Key    ${employee}    name
    END
    
    Log    Streamed ${count} employees successfully

TC010: Employee Field Validation
    [Documentation]    Validate employee field types and values
    [Tags]    SCRUM-29    validation    data-integrity    grpc
    
    ${employee}=    Get Employee By ID    1
    
    # Verify field types and values
    ${id}=    Get From Dictionary    ${employee}    id
    Should Be True    isinstance($id, int)
    
    ${name}=    Get From Dictionary    ${employee}    name
    Should Not Be Empty    ${name}
    
    ${age}=    Get From Dictionary    ${employee}    age
    Should Be True    ${age} > 0
    Should Be True    ${age} < 100
    
    ${salary}=    Get From Dictionary    ${employee}    salary
    Should Be True    ${salary} > 0
    
    Log    All field validations passed

TC011: Handle Non-Existent Employee
    [Documentation]    Verify error handling for non-existent employee
    [Tags]    SCRUM-30    error-handling    negative    grpc
    
    # Try to get employee with ID that doesn't exist
    Run Keyword And Expect Error    *NOT_FOUND*
    ...    Get Employee By ID    99999
    
    Log    Error handling works correctly for non-existent employee

TC012: Create Multiple Employees
    [Documentation]    Create multiple employees in sequence
    [Tags]    SCRUM-31    creation    batch    grpc
    
    # Create multiple employees
    ${emp1}=    Create Test Employee    Test User 1    QA
    ${emp2}=    Create Test Employee    Test User 2    QA
    ${emp3}=    Create Test Employee    Test User 3    QA
    
    # Verify each can be read back, with its own id. Not the total count: tests running in parallel create too
    FOR    ${emp}    IN    ${emp1}    ${emp2}    ${emp3}
        ${read_back}=    Get Employee By ID    ${emp['id']}
        Employee Should Have Field    ${read_back}    name    ${emp['name']}
    END
    Should Not Be Equal    ${emp1['id']}    ${emp2['id']}
    Should Not Be Equal    ${emp2['id']}    ${emp3['id']}
    
    # Search for QA employees
    ${qa_employees}=    Search Employees By Department    QA
    ${qa_count}=    Get Length    ${qa_employees}
    Should Be True    ${qa_count} >= 3
    
    Log    Created 3 test employees successfully

TC013: End-to-End CRUD Test
    [Documentation]    Complete CRUD operations workflow
    [Tags]    SCRUM-32    e2e    crud    grpc
    
    # CREATE
    Log    Step 1: Creating employee
    ${employee}=    Create Employee
    ...    E2E Test User
    ...    e2e@company.com
    ...    IT
    ...    26
    ...    60000
    ${emp_id}=    Get From Dictionary    ${employee}    id
    
    # READ
    Log    Step 2: Reading created employee
    ${read_employee}=    Get Employee By ID    ${emp_id}
    Employee Should Have Field    ${read_employee}    name    E2E Test User
    
    # UPDATE
    Log    Step 3: Updating employee
    ${updated}=    Update Employee
    ...    ${emp_id}
    ...    E2E Updated User
    ...    e2e.updated@company.com
    ...    IT
    ...    27
    ...    65000
    Employee Should Have Field    ${updated}    name    E2E Updated User
    
    # DELETE
    Log    Step 4: Deleting employee
    ${result}=    Delete Employee    ${emp_id}
    Should Be True    ${result['success']}
    
    # VERIFY DELETION
    Log    Step 5: Verifying deletion
    Run Keyword And Expect Error    *NOT_FOUND*
    ...    Get Employee By ID    ${emp_id}
    
    Log    E2E CRUD test completed successfully

TC014: Verify Employee Data Integrity
    [Documentation]    Verify data consistency across operations
    [Tags]    SCRUM-33    integrity    validation    grpc
    
    # Get all employees
    ${all_employees}=    Get All Employees
    
    # Search by department and sum
    ${eng_emps}=    Search Employees By Department    Engineering
    ${mkt_emps}=    Search Employees By Department    Marketing
    ${sales_emps}=    Search Employees By Department    Sales
    ${hr_emps}=    Search Employees By Department    HR
    
    ${eng_count}=    Get Length    ${eng_emps}
    ${mkt_count}=    Get Length    ${mkt_emps}
    ${sales_count}=    Get Length    ${sales_emps}
    ${hr_count}=    Get Length    ${hr_emps}
    
    # Verify totals match (accounting for other departments)
    ${dept_total}=    Evaluate    ${eng_count} + ${mkt_count} + ${sales_count} + ${hr_count}
    ${all_count}=    Get Length    ${all_employees}
    
    Should Be True    ${dept_total} <= ${all_count}
    
    Log    Data integrity verified

TC015: Performance Test - Multiple Operations
    [Documentation]    Test multiple operations in quick succession
    [Tags]    SCRUM-34    performance    stress    grpc
    
    # Perform multiple gets
    FOR    ${i}    IN RANGE    1    6
        ${employee}=    Get Employee By ID    ${i}
        Should Not Be Empty    ${employee}
    END
    
    # Perform multiple searches
    FOR    ${dept}    IN    Engineering    Marketing    Sales
        ${employees}=    Search Employees By Department    ${dept}
        Should Not Be Empty    ${employees}
    END
    
    Log    Performance test completed successfully

TC016: Plain Text Connection Is Refused
    [Documentation]    The server only speaks TLS: a client without TLS cannot connect
    [Tags]    SCRUM-98    security    tls    grpc
    GRPC Connection Should Be Refused    plain text    ${GRPC_HOST}    ${GRPC_PORT}

TC017: Client Without Certificate Is Refused
    [Documentation]    Mutual TLS: the server refuses a TLS client that shows no certificate
    [Tags]    SCRUM-99    security    mtls    grpc
    GRPC Connection Should Be Refused    no client certificate    ${GRPC_HOST}    ${GRPC_PORT}

TC018: Client Certificate From Another CA Is Refused
    [Documentation]    The server accepts only client certificates signed by the lab CA
    [Tags]    SCRUM-100    security    mtls    grpc
    GRPC Connection Should Be Refused    untrusted client certificate    ${GRPC_HOST}    ${GRPC_PORT}

TC019: Server Certificate From Another CA Is Not Trusted
    [Documentation]    The client checks the server: it refuses a server whose certificate its CA did not sign
    [Tags]    SCRUM-101    security    tls    grpc
    GRPC Connection Should Be Refused    untrusted server certificate    ${GRPC_HOST}    ${GRPC_PORT}

TC020: Server Certificate For Another Name Is Not Trusted
    [Documentation]    The client checks the server's certificate is for the name it connects to
    [Tags]    SCRUM-102    security    tls    grpc
    GRPC Connection Should Be Refused    wrong server name    ${GRPC_HOST}    ${GRPC_PORT}
