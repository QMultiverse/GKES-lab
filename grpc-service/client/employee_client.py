"""
gRPC Employee Service Client
Python client for connecting to EmployeeService

The server only accepts mutual TLS (mTLS): the client checks the server's certificate against the lab CA, and
shows its own certificate (robot-tests by default). Certificates are in certs/ (".\\run.ps1 certs" makes them;
LAB_CERT_DIR points elsewhere).
"""

import grpc
import sys
import os
from pathlib import Path

# Add generated directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'generated'))

import employee_pb2
import employee_pb2_grpc

CERT_DIR = Path(os.environ.get('LAB_CERT_DIR') or Path(__file__).resolve().parents[2] / 'certs')
DEFAULT_CA = CERT_DIR / 'ca.crt'
DEFAULT_CLIENT_CERT = CERT_DIR / 'robot-tests.crt'
DEFAULT_CLIENT_KEY = CERT_DIR / 'robot-tests.key'


def _read(path, what):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"{what} not found: {path}. Run .\\run.ps1 certs first.")
    return path.read_bytes()


def make_channel(host='localhost', port=50051, ca_cert=DEFAULT_CA, client_cert=DEFAULT_CLIENT_CERT,
                 client_key=DEFAULT_CLIENT_KEY, server_name=None, insecure=False):
    """
    A channel to the server.

    ca_cert: the CA the server's certificate must be signed by
    client_cert, client_key: this client's certificate and key; both None to connect without one
    server_name: check the server's certificate for this name instead of host
    insecure: a plain-text channel, without TLS (only to show that the server refuses it)
    """
    target = f'{host}:{port}'
    if insecure:
        return grpc.insecure_channel(target)
    root = _read(ca_cert, 'CA certificate')
    if client_cert:
        creds = grpc.ssl_channel_credentials(root_certificates=root,
                                             private_key=_read(client_key, 'Client key'),
                                             certificate_chain=_read(client_cert, 'Client certificate'))
    else:
        creds = grpc.ssl_channel_credentials(root_certificates=root)
    options = [('grpc.ssl_target_name_override', server_name)] if server_name else []
    return grpc.secure_channel(target, creds, options=options)


class EmployeeClient:
    """Client for EmployeeService gRPC API"""
    
    def __init__(self, host='localhost', port=50051, **tls):
        """
        Initialize the gRPC client
        
        Args:
            host: gRPC server host
            port: gRPC server port
            tls: certificate options of make_channel (the lab's robot-tests certificate by default)
        """
        self.channel = make_channel(host, port, **tls)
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
