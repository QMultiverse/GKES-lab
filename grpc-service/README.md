# gRPC Employee Service with Robot Framework Tests

## Overview
Complete gRPC service implementation with Robot Framework test automation. Includes:
- Protocol Buffer definitions (.proto files)
- Python gRPC server implementation
- Python gRPC client wrapper
- Robot Framework test library
- 15 comprehensive test cases

## Project Structure
```
grpc-robot-tests/
├── protos/
│   └── employee.proto              # Protocol Buffer definitions
├── generated/                      # Auto-generated from protos (created during setup)
│   ├── employee_pb2.py            # Protocol Buffer messages
│   └── employee_pb2_grpc.py       # gRPC service stubs
├── server/
│   └── employee_server.py         # gRPC server implementation
├── client/
│   ├── employee_client.py         # Python gRPC client wrapper
│   └── GrpcEmployeeLibrary.py     # Robot Framework library
├── keywords/
│   └── grpc.robot                 # Reusable Robot keywords
├── tests/
│   └── grpc_employee_tests.robot  # Test scenarios
├── requirements.txt               # Python dependencies
├── generate_protos.bat            # Windows: Generate proto code
├── generate_protos.sh             # Linux/Mac: Generate proto code
└── README.md                      # This file
```

## Quick Start

### Step 1: Install Dependencies
```cmd
pip install -r requirements.txt
```

### Step 2: Generate Python Code from Protos
```cmd
# Windows
generate_protos.bat

# Linux/Mac
chmod +x generate_protos.sh
./generate_protos.sh
```

This creates the `generated/` directory with:
- `employee_pb2.py` - Protocol Buffer message classes
- `employee_pb2_grpc.py` - gRPC service client/server stubs

### Step 3: Start the gRPC Server
```cmd
# Open a terminal and run:
python server/employee_server.py
```

You should see:
```
Starting gRPC server on [::]:50051
Server started successfully!
```

Leave this terminal running.

### Step 4: Run Tests
```cmd
# In a new terminal:
robot tests/grpc_employee_tests.robot
```

## Protocol Buffer Service Definition

### Employee Service (employee.proto)

**Available RPCs:**
- `GetEmployee` - Get employee by ID
- `GetAllEmployees` - Get all employees
- `CreateEmployee` - Create new employee
- `UpdateEmployee` - Update existing employee
- `DeleteEmployee` - Delete employee
- `SearchByDepartment` - Search by department
- `StreamEmployees` - Server streaming of all employees

**Message Types:**
- `EmployeeRequest` - Request with employee ID
- `CreateEmployeeRequest` - Data for new employee
- `UpdateEmployeeRequest` - Data for employee update
- `DepartmentRequest` - Department search request
- `EmployeeResponse` - Employee data response
- `EmployeeListResponse` - List of employees
- `DeleteResponse` - Deletion confirmation

## Testing the Service

### Manual Testing with Python Client

```python
from client.employee_client import EmployeeClient

# Create client
client = EmployeeClient(host='localhost', port=50051)

# Get all employees
response = client.get_all_employees()
print(f"Total: {response.total_count}")

# Get specific employee
emp = client.get_employee(1)
print(f"{emp.name} - {emp.department}")

# Create new employee
new_emp = client.create_employee(
    name="Test User",
    email="test@company.com",
    department="IT",
    age=30,
    salary=70000
)
print(f"Created: {new_emp.id}")

# Search by department
eng_emps = client.search_by_department("Engineering")
print(f"Engineering: {eng_emps.total_count}")

client.close()
```

### Running Robot Framework Tests

**Run all tests:**
```cmd
robot tests/grpc_employee_tests.robot
```

**Run specific test:**
```cmd
robot --test "TC001*" tests/grpc_employee_tests.robot
```

**Run by tag:**
```cmd
robot --include smoke tests/grpc_employee_tests.robot
robot --include crud tests/grpc_employee_tests.robot
robot --include search tests/grpc_employee_tests.robot
```

**Generate detailed reports:**
```cmd
robot --outputdir results tests/grpc_employee_tests.robot
```

## Test Cases Overview

| Test Case | Description | Tags |
|-----------|-------------|------|
| TC001 | Verify gRPC Server Connection | smoke, connection |
| TC002 | Get Employee By ID | retrieval, smoke |
| TC003 | Get All Employees | retrieval, list |
| TC004 | Create New Employee | creation, modification |
| TC005 | Update Employee | modification, update |
| TC006 | Delete Employee | deletion, modification |
| TC007 | Search By Department | search, query |
| TC008 | Search Multiple Departments | search, query |
| TC009 | Server Streaming | streaming, advanced |
| TC010 | Employee Field Validation | validation, data-integrity |
| TC011 | Handle Non-Existent Employee | error-handling, negative |
| TC012 | Create Multiple Employees | creation, batch |
| TC013 | End-to-End CRUD Test | e2e, crud |
| TC014 | Verify Employee Data Integrity | integrity, validation |
| TC015 | Performance Test | performance, stress |

## Robot Framework Library Keywords

### Connection Keywords
- `Connect To GRPC Server` - Connect to gRPC server
- `Disconnect From GRPC Server` - Disconnect from server

### Employee Operations
- `Get Employee By ID` - Retrieve employee by ID
- `Get All Employees` - Get all employees
- `Create Employee` - Create new employee
- `Update Employee` - Update existing employee
- `Delete Employee` - Delete employee
- `Search Employees By Department` - Search by department
- `Stream All Employees` - Stream all employees

### Validation Keywords
- `Employee Should Have Field` - Verify field value
- `Employees List Should Have Count` - Verify list count
- `Get Employee Count` - Get total employee count

### Helper Keywords (grpc.robot)
- `Setup GRPC Connection` - Setup connection
- `Teardown GRPC Connection` - Cleanup connection
- `Verify Employee Exists` - Check employee exists
- `Create Test Employee` - Create test employee
- `Search And Verify Department` - Search with validation
- `Verify All Employees Have Same Department` - Validate department

## Default Server Data

The server starts with 5 employees:

| ID | Name | Department | Age | Salary |
|----|------|------------|-----|--------|
| 1 | John Doe | Engineering | 30 | $75,000 |
| 2 | Jane Smith | Marketing | 28 | $65,000 |
| 3 | Bob Johnson | Sales | 35 | $70,000 |
| 4 | Alice Williams | Engineering | 32 | $80,000 |
| 5 | Charlie Brown | HR | 29 | $60,000 |

## Configuration

### Change Server Port

**Server (employee_server.py):**
```python
if __name__ == '__main__':
    serve(port=50052)  # Change port here
```

**Tests (keywords/grpc.robot):**
```robot
*** Variables ***
${GRPC_PORT}    50052
```

### Change Server Host

For remote server testing:

```robot
*** Variables ***
${GRPC_HOST}    remote-server.com
${GRPC_PORT}    50051
```

## Troubleshooting

### Issue: "No module named 'employee_pb2'"
**Solution:** Generate proto files first
```cmd
generate_protos.bat
```

### Issue: "failed to connect to all addresses"
**Solution:** Ensure server is running
```cmd
python server/employee_server.py
```

### Issue: "Address already in use"
**Solution:** Kill process using port 50051
```cmd
# Windows
netstat -ano | findstr :50051
taskkill /PID <PID> /F

# Linux/Mac
lsof -ti:50051 | xargs kill -9
```

### Issue: Proto generation fails
**Solution:** Ensure grpcio-tools is installed
```cmd
pip install grpcio-tools==1.60.0
```

## Advanced Usage

### Adding New RPC Methods

1. **Update employee.proto:**
```protobuf
service EmployeeService {
  rpc GetEmployeesByAge (AgeRangeRequest) returns (EmployeeListResponse);
}

message AgeRangeRequest {
  int32 min_age = 1;
  int32 max_age = 2;
}
```

2. **Regenerate proto files:**
```cmd
generate_protos.bat
```

3. **Implement in server/employee_server.py:**
```python
def GetEmployeesByAge(self, request, context):
    matching = [
        employee_pb2.EmployeeResponse(**emp)
        for emp in self.employees.values()
        if request.min_age <= emp['age'] <= request.max_age
    ]
    return employee_pb2.EmployeeListResponse(
        employees=matching,
        total_count=len(matching)
    )
```

4. **Add to client/employee_client.py:**
```python
def get_employees_by_age(self, min_age, max_age):
    request = employee_pb2.AgeRangeRequest(
        min_age=min_age,
        max_age=max_age
    )
    return self.stub.GetEmployeesByAge(request)
```

5. **Add Robot Framework keyword:**
```python
def search_employees_by_age(self, min_age, max_age):
    response = self.client.get_employees_by_age(
        int(min_age), 
        int(max_age)
    )
    # Convert to list...
```

6. **Write tests:**
```robot
Search By Age Range
    ${employees}=    Search Employees By Age    25    35
    Should Not Be Empty    ${employees}
```

### Client-Side Streaming Example

**In proto:**
```protobuf
rpc BatchCreateEmployees (stream CreateEmployeeRequest) 
    returns (EmployeeListResponse);
```

**Implementation** requires more complex streaming logic.

### Bi-directional Streaming Example

**In proto:**
```protobuf
rpc Chat (stream ChatMessage) returns (stream ChatMessage);
```

## Best Practices

1. **Always generate protos first** - Before running server or tests
2. **Keep server running** - Use separate terminal for server
3. **Use descriptive test names** - Follow TC### convention
4. **Tag tests appropriately** - Enables easy filtering
5. **Verify data after operations** - Always check results
6. **Handle errors gracefully** - Use try-except in Python
7. **Log important information** - Use log_both() method
8. **Clean up test data** - Delete test employees after tests

## Example Test Writing

```robot
TC016: My Custom Test
    [Documentation]    Test custom employee operation
    [Tags]    custom
    
    # Setup
    ${initial_count}=    Get Employee Count
    
    # Perform operation
    ${employee}=    Create Employee
    ...    Custom Name
    ...    custom@test.com
    ...    Custom Dept
    ...    30
    ...    75000
    
    # Verify
    Employee Should Have Field    ${employee}    name    Custom Name
    
    # Cleanup if needed
    Delete Employee    ${employee['id']}
    
    Log    Test completed successfully
```

## License
Internal use only - Company confidential
