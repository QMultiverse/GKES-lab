# gRPC Employee Service - Quick Start Guide

## 🚀 What You Have

A complete gRPC service with Robot Framework tests:
- ✅ Protocol Buffer definitions (employee.proto)
- ✅ Python gRPC server (with 5 sample employees)
- ✅ Python gRPC client wrapper
- ✅ Robot Framework test library
- ✅ 15 comprehensive test cases
- ✅ Auto-generated proto code (employee_pb2.py, employee_pb2_grpc.py)

## ⚡ Quick Start (3 Steps)

### Step 1: Install Dependencies
```cmd
cd grpc-robot-tests
pip install -r requirements.txt
```

**Required packages:**
- grpcio (gRPC runtime)
- grpcio-tools (Proto compiler)
- protobuf (Protocol Buffers)
- robotframework (Test framework)

### Step 2: Generate Proto Files (Already Done!)
The proto files are already generated in the `generated/` folder:
- `employee_pb2.py` - Protocol Buffer messages
- `employee_pb2_grpc.py` - gRPC service stubs

**If you need to regenerate:**
```cmd
# Windows
generate_protos.bat

# Linux/Mac
./generate_protos.sh
```

### Step 3A: Start the gRPC Server
```cmd
# Open Terminal 1
python server/employee_server.py
```

**Expected output:**
```
Starting gRPC server on [::]:50051
Server started successfully!
```

**Keep this terminal running!**

### Step 3B: Run Tests
```cmd
# Open Terminal 2
robot tests/grpc_employee_tests.robot
```

## 📊 What the Tests Do

| # | Test | What It Tests |
|---|------|---------------|
| TC001 | Connection | Verify server is reachable |
| TC002 | Get Employee | Get employee by ID |
| TC003 | Get All | Get all employees |
| TC004 | Create | Create new employee |
| TC005 | Update | Update existing employee |
| TC006 | Delete | Delete employee |
| TC007 | Search | Search by department |
| TC008 | Multi-Search | Search multiple departments |
| TC009 | Streaming | Server-side streaming |
| TC010 | Validation | Field validation |
| TC011 | Error Handling | Handle non-existent employee |
| TC012 | Batch Create | Create multiple employees |
| TC013 | End-to-End CRUD | Complete CRUD workflow |
| TC014 | Data Integrity | Verify data consistency |
| TC015 | Performance | Multiple operations test |

## 🎯 Common Commands

### Run Specific Tests
```cmd
# Smoke tests only
robot --include smoke tests/grpc_employee_tests.robot

# CRUD operations
robot --include crud tests/grpc_employee_tests.robot

# Search tests
robot --include search tests/grpc_employee_tests.robot

# Error handling
robot --include error-handling tests/grpc_employee_tests.robot
```

### Run Single Test
```cmd
robot --test "TC001*" tests/grpc_employee_tests.robot
robot --test "TC013*" tests/grpc_employee_tests.robot
```

### Generate Reports
```cmd
robot --outputdir results tests/grpc_employee_tests.robot
start results\report.html
```

## 🔧 Manual Testing with Python

### Test Server Manually
```python
from client.employee_client import EmployeeClient

# Connect
client = EmployeeClient()

# Get all employees
all_emps = client.get_all_employees()
print(f"Total: {all_emps.total_count}")

# Get specific employee
emp = client.get_employee(1)
print(f"{emp.name} - {emp.department}")

# Create employee
new = client.create_employee(
    "Test User", 
    "test@company.com", 
    "IT", 
    30, 
    70000
)
print(f"Created ID: {new.id}")

# Search by department
eng = client.search_by_department("Engineering")
print(f"Engineering: {eng.total_count} employees")

client.close()
```

Save as `test_manual.py` and run:
```cmd
python test_manual.py
```

## 📋 Default Server Data

The server starts with 5 employees:

```
ID  Name              Department    Age  Salary
1   John Doe          Engineering   30   $75,000
2   Jane Smith        Marketing     28   $65,000
3   Bob Johnson       Sales         35   $70,000
4   Alice Williams    Engineering   32   $80,000
5   Charlie Brown     HR            29   $60,000
```

## 🎨 Protocol Buffer Service

### Available RPCs

```protobuf
service EmployeeService {
  rpc GetEmployee (EmployeeRequest) returns (EmployeeResponse);
  rpc GetAllEmployees (EmptyRequest) returns (EmployeeListResponse);
  rpc CreateEmployee (CreateEmployeeRequest) returns (EmployeeResponse);
  rpc UpdateEmployee (UpdateEmployeeRequest) returns (EmployeeResponse);
  rpc DeleteEmployee (EmployeeRequest) returns (DeleteResponse);
  rpc SearchByDepartment (DepartmentRequest) returns (EmployeeListResponse);
  rpc StreamEmployees (EmptyRequest) returns (stream EmployeeResponse);
}
```

### Message Types

- `EmployeeRequest` - Request with employee ID
- `CreateEmployeeRequest` - New employee data
- `UpdateEmployeeRequest` - Update employee data
- `DepartmentRequest` - Department search
- `EmployeeResponse` - Employee details
- `EmployeeListResponse` - List of employees
- `DeleteResponse` - Delete confirmation

## 🐛 Troubleshooting

### Error: "No module named 'employee_pb2'"
**Problem:** Proto files not generated
**Solution:**
```cmd
generate_protos.bat
```

### Error: "failed to connect to all addresses"
**Problem:** Server not running
**Solution:**
```cmd
python server/employee_server.py
```

### Error: "Address already in use"
**Problem:** Port 50051 already in use
**Solution:**
```cmd
# Windows
netstat -ano | findstr :50051
taskkill /PID <PID> /F

# Linux/Mac
lsof -ti:50051 | xargs kill -9
```

### Tests fail with connection error
**Checklist:**
1. ✅ Is server running? Check Terminal 1
2. ✅ Are protos generated? Check `generated/` folder
3. ✅ Are dependencies installed? Run `pip list`
4. ✅ Is port 50051 free? Check with netstat

## 📁 Project Structure

```
grpc-robot-tests/
├── protos/
│   └── employee.proto           # Service definition
├── generated/                   # Auto-generated (don't edit!)
│   ├── employee_pb2.py         # Message classes
│   └── employee_pb2_grpc.py    # Service stubs
├── server/
│   └── employee_server.py      # gRPC server
├── client/
│   ├── employee_client.py      # Python client
│   └── GrpcEmployeeLibrary.py  # Robot library
├── keywords/
│   └── grpc.robot              # Reusable keywords
├── tests/
│   └── grpc_employee_tests.robot  # Test cases
└── requirements.txt
```

## 🎓 Learning Resources

### Understanding gRPC
- **What is gRPC?** High-performance RPC framework
- **What are Protocol Buffers?** Language-neutral data serialization
- **Why use gRPC?** Fast, efficient, type-safe APIs

### Key Concepts
- **Unary RPC** - Single request, single response (GetEmployee)
- **Server Streaming** - Single request, stream of responses (StreamEmployees)
- **Message Types** - Defined in .proto files
- **Service Definition** - RPC methods in service block

### Proto File Syntax
```protobuf
syntax = "proto3";              // Version
package employee;               // Namespace

service EmployeeService {       // Service definition
  rpc GetEmployee (...) ...;    // RPC method
}

message EmployeeRequest {       // Message type
  int32 id = 1;                // Field with number
}
```

## 💡 Next Steps

1. ✅ Run the sample tests to verify setup
2. ✅ Try manual testing with Python client
3. ✅ Examine the .proto file to understand service
4. ✅ Review test cases in grpc_employee_tests.robot
5. ✅ Write your own test case
6. ✅ Add a new RPC method to the service
7. ✅ Explore server-side streaming

## 🔥 Pro Tips

- **Run server in background:** Use `start /B python server/employee_server.py`
- **Auto-restart server:** Use tools like `nodemon` or `watchdog`
- **Debug tests:** Add `Set Log Level DEBUG` in robot tests
- **View proto docs:** Use `protoc --doc_out` to generate documentation
- **Test from command line:** Use `grpcurl` tool

## 📞 Support

For issues:
1. Check server is running: Look at Terminal 1
2. Check proto files generated: `dir generated`
3. Review test logs: `results/log.html`
4. Check README.md for detailed documentation

---

**Ready to go!** Start server, run tests, and explore gRPC! 🚀
