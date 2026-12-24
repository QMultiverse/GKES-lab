"""
Simple gRPC Client Example
Demonstrates how to use the gRPC Employee Service from Python
"""

import grpc
import sys
import os

# Add generated directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'generated'))

import employee_pb2
import employee_pb2_grpc
from employee_client import make_channel


def run_client_example():
    """Run example gRPC client operations"""
    
    # Create a channel to the server: mutual TLS with the lab certificates (certs/, made by .\run.ps1 certs)
    channel = make_channel('localhost', 50051)
    
    # Create a stub (client)
    stub = employee_pb2_grpc.EmployeeServiceStub(channel)
    
    print("=" * 60)
    print("gRPC Employee Service - Python Client Example")
    print("=" * 60)
    print()
    
    # Example 1: Create a new employee
    print("1. Creating a new employee...")
    create_request = employee_pb2.CreateEmployeeRequest(
        name="Python Test Employee",
        email="python@example.com",
        age=28,
        department="Development",
        salary=72000.0,
        hire_date="2024-01-20"
    )
    
    create_response = stub.CreateEmployee(create_request)
    
    if create_response.success:
        print(f"   ✓ {create_response.message}")
        employee_id = create_response.employee.id
        print(f"   Employee ID: {employee_id}")
    else:
        print(f"   ✗ {create_response.message}")
        return
    
    print()
    
    # Example 2: Get the employee we just created
    print("2. Retrieving employee by ID...")
    get_request = employee_pb2.GetEmployeeRequest(id=employee_id)
    get_response = stub.GetEmployee(get_request)
    
    if get_response.success:
        emp = get_response.employee
        print(f"   ✓ Retrieved: {emp.name}")
        print(f"   Email: {emp.email}")
        print(f"   Age: {emp.age}")
        print(f"   Department: {emp.department}")
        print(f"   Salary: ${emp.salary:,.2f}")
        print(f"   Hire Date: {emp.hire_date}")
    else:
        print(f"   ✗ {get_response.message}")
    
    print()
    
    # Example 3: Update the employee
    print("3. Updating employee information...")
    update_request = employee_pb2.UpdateEmployeeRequest(
        id=employee_id,
        name="Python Test Employee - Updated",
        email="python.updated@example.com",
        age=29,
        department="Development",
        salary=78000.0,
        hire_date="2024-01-20"
    )
    
    update_response = stub.UpdateEmployee(update_request)
    
    if update_response.success:
        print(f"   ✓ {update_response.message}")
        print(f"   New name: {update_response.employee.name}")
        print(f"   New salary: ${update_response.employee.salary:,.2f}")
    else:
        print(f"   ✗ {update_response.message}")
    
    print()
    
    # Example 4: List all employees
    print("4. Listing all employees...")
    list_request = employee_pb2.ListEmployeesRequest(page_size=10, page_number=1)
    list_response = stub.ListEmployees(list_request)
    
    if list_response.success:
        print(f"   ✓ Found {list_response.total_count} total employees")
        print(f"   Showing {len(list_response.employees)} employees:")
        for emp in list_response.employees:
            print(f"   - {emp.name} ({emp.department}) - ${emp.salary:,.2f}")
    else:
        print(f"   ✗ {list_response.message}")
    
    print()
    
    # Example 5: Search by department
    print("5. Searching employees by department (Engineering)...")
    search_request = employee_pb2.SearchRequest(department="Engineering")
    search_response = stub.SearchEmployeesByDepartment(search_request)
    
    if search_response.success:
        print(f"   ✓ Found {len(search_response.employees)} employees in Engineering")
        for emp in search_response.employees:
            print(f"   - {emp.name} ({emp.email})")
    else:
        print(f"   ✗ {search_response.message}")
    
    print()
    
    # Example 6: Server streaming
    print("6. Streaming all employees (server streaming)...")
    stream_request = employee_pb2.StreamEmployeesRequest()
    
    employee_count = 0
    for response in stub.StreamEmployees(stream_request):
        if response.success:
            employee_count += 1
            emp = response.employee
            print(f"   Received: {emp.name} - {emp.department}")
    
    print(f"   ✓ Streamed {employee_count} employees")
    
    print()
    
    # Example 7: Delete the employee
    print("7. Deleting employee...")
    delete_request = employee_pb2.DeleteEmployeeRequest(id=employee_id)
    delete_response = stub.DeleteEmployee(delete_request)
    
    if delete_response.success:
        print(f"   ✓ {delete_response.message}")
    else:
        print(f"   ✗ {delete_response.message}")
    
    print()
    
    # Close the channel
    channel.close()
    
    print("=" * 60)
    print("Example completed successfully!")
    print("=" * 60)


if __name__ == '__main__':
    try:
        run_client_example()
    except grpc.RpcError as e:
        print(f"\nERROR: Failed to connect to gRPC server")
        print(f"Status: {e.code()}")
        print(f"Details: {e.details()}")
        print("\nMake sure the server is running:")
        print("  python server/employee_server.py")
        sys.exit(1)
    except Exception as e:
        print(f"\nERROR: {str(e)}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
