"""
gRPC Employee Service Client
Python client for connecting to EmployeeService
"""

import grpc
import sys
import os

# Add generated directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'generated'))

import employee_pb2
import employee_pb2_grpc


class EmployeeClient:
    """Client for EmployeeService gRPC API"""
    
    def __init__(self, host='localhost', port=50051):
        """
        Initialize the gRPC client
        
        Args:
            host: gRPC server host
            port: gRPC server port
        """
        self.channel = grpc.insecure_channel(f'{host}:{port}')
        self.stub = employee_pb2_grpc.EmployeeServiceStub(self.channel)
    
    def get_employee(self, employee_id):
        """
        Get an employee by ID
        
        Args:
            employee_id: Employee ID
            
        Returns:
            EmployeeResponse object
        """
        request = employee_pb2.EmployeeRequest(id=employee_id)
        return self.stub.GetEmployee(request)
    
    def get_all_employees(self):
        """
        Get all employees
        
        Returns:
            EmployeeListResponse object
        """
        request = employee_pb2.EmptyRequest()
        return self.stub.GetAllEmployees(request)
    
    def create_employee(self, name, email, department, age, salary):
        """
        Create a new employee
        
        Args:
            name: Employee name
            email: Employee email
            department: Department name
            age: Employee age
            salary: Employee salary
            
        Returns:
            EmployeeResponse object
        """
        request = employee_pb2.CreateEmployeeRequest(
            name=name,
            email=email,
            department=department,
            age=age,
            salary=salary
        )
        return self.stub.CreateEmployee(request)
    
    def update_employee(self, employee_id, name, email, department, age, salary):
        """
        Update an existing employee
        
        Args:
            employee_id: Employee ID
            name: Employee name
            email: Employee email
            department: Department name
            age: Employee age
            salary: Employee salary
            
        Returns:
            EmployeeResponse object
        """
        request = employee_pb2.UpdateEmployeeRequest(
            id=employee_id,
            name=name,
            email=email,
            department=department,
            age=age,
            salary=salary
        )
        return self.stub.UpdateEmployee(request)
    
    def delete_employee(self, employee_id):
        """
        Delete an employee
        
        Args:
            employee_id: Employee ID
            
        Returns:
            DeleteResponse object
        """
        request = employee_pb2.EmployeeRequest(id=employee_id)
        return self.stub.DeleteEmployee(request)
    
    def search_by_department(self, department):
        """
        Search employees by department
        
        Args:
            department: Department name
            
        Returns:
            EmployeeListResponse object
        """
        request = employee_pb2.DepartmentRequest(department=department)
        return self.stub.SearchByDepartment(request)
    
    def stream_employees(self):
        """
        Stream all employees (server streaming)
        
        Returns:
            Generator of EmployeeResponse objects
        """
        request = employee_pb2.EmptyRequest()
        for employee in self.stub.StreamEmployees(request):
            yield employee
    
    def close(self):
        """Close the gRPC channel"""
        self.channel.close()


if __name__ == '__main__':
    # Example usage
    client = EmployeeClient()
    
    print("=== Get All Employees ===")
    response = client.get_all_employees()
    print(f"Total employees: {response.total_count}")
    for emp in response.employees:
        print(f"  {emp.id}: {emp.name} - {emp.department}")
    
    print("\n=== Get Employee by ID ===")
    emp = client.get_employee(1)
    print(f"Employee: {emp.name}, Email: {emp.email}, Salary: ${emp.salary}")
    
    print("\n=== Create Employee ===")
    new_emp = client.create_employee(
        name="Test User",
        email="test@company.com",
        department="QA",
        age=25,
        salary=55000.0
    )
    print(f"Created: {new_emp.id} - {new_emp.name}")
    
    print("\n=== Search by Department ===")
    eng_employees = client.search_by_department("Engineering")
    print(f"Engineering employees: {eng_employees.total_count}")
    for emp in eng_employees.employees:
        print(f"  {emp.name}")
    
    client.close()
