"""
gRPC Employee Service Library for Robot Framework
Provides keywords for testing gRPC EmployeeService
"""

import sys
import os
from robot.api import logger
# gRPC logs each refused TLS handshake to the console; the security tests check and report those themselves
os.environ.setdefault('GRPC_VERBOSITY', 'ERROR')
import grpc

# Add paths
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'generated'))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'client'))

import employee_pb2
from employee_client import CERT_DIR, EmployeeClient

# The connections the server must refuse (keyword "GRPC Connection Should Be Refused"): the make_channel options
# for each. "untrusted" certificates come from a second CA the lab does not trust (security/make_certs.py).
UNTRUSTED = CERT_DIR / 'untrusted'
REFUSED_CONNECTIONS = {
    'plain text': {'insecure': True},
    'no client certificate': {'client_cert': None, 'client_key': None},
    'untrusted client certificate': {'client_cert': UNTRUSTED / 'robot-tests.crt',
                                     'client_key': UNTRUSTED / 'robot-tests.key'},
    'untrusted server certificate': {'ca_cert': UNTRUSTED / 'ca.crt'},
    'wrong server name': {'server_name': 'wrong.example'},
}


class GrpcEmployeeLibrary:
    """Library for gRPC Employee Service operations"""
    
    ROBOT_LIBRARY_SCOPE = 'GLOBAL'
    
    def __init__(self):
        """Initialize the library"""
        self.client = None
        self.last_response = None
        self.last_error = None
        
    def log_both(self, message):
        """Helper to log to both console and log file"""
        logger.info(message)
        logger.console(message)
    
    def connect_to_grpc_server(self, host='localhost', port=50051):
        """
        Connect to gRPC Employee Service
        
        Args:
            host: gRPC server host (default: localhost)
            port: gRPC server port (default: 50051)
            
        Example:
            | Connect To GRPC Server | localhost | 50051 |
        """
        try:
            self.client = EmployeeClient(host=host, port=int(port))
            self.log_both(f"Connected to gRPC server at {host}:{port}")
            
            # Test connection by getting all employees
            response = self.client.get_all_employees()
            self.log_both(f"Connection verified - {response.total_count} employees found")
            
        except Exception as e:
            self.log_both(f"ERROR: Failed to connect to gRPC server: {str(e)}")
            raise
    
    def grpc_connection_should_be_refused(self, connection, host='localhost', port=50051):
        """
        Opens a separate connection of the given kind and checks the server refuses it (the connection made by
        Connect To GRPC Server is not touched). Returns the error.

        connection: plain text | no client certificate | untrusted client certificate |
                    untrusted server certificate | wrong server name

        Example:
            | GRPC Connection Should Be Refused | no client certificate |
        """
        if connection not in REFUSED_CONNECTIONS:
            raise ValueError(f"Unknown connection '{connection}': use {', '.join(REFUSED_CONNECTIONS)}")
        client = EmployeeClient(host=host, port=int(port), **REFUSED_CONNECTIONS[connection])
        try:
            response = client.stub.GetAllEmployees(employee_pb2.EmptyRequest(), timeout=10)
        except grpc.RpcError as e:
            if e.code() != grpc.StatusCode.UNAVAILABLE:
                raise AssertionError(f"Expected the connection to be refused (UNAVAILABLE), got {e.code().name}: "
                                     f"{e.details()}")
            self.log_both(f"Refused as expected ({connection}): {e.code().name}")
            logger.info(f"Details: {e.details()}")
            return f"{e.code().name}: {e.details()}"
        finally:
            client.close()
        raise AssertionError(f"The server accepted a connection with {connection} "
                             f"({response.total_count} employees returned)")

    def disconnect_from_grpc_server(self):
        """
        Disconnect from gRPC server
        
        Example:
            | Disconnect From GRPC Server |
        """
        if self.client:
            self.client.close()
            self.log_both("Disconnected from gRPC server")
            self.client = None
    
    def get_employee_by_id(self, employee_id):
        """
        Get an employee by ID
        
        Args:
            employee_id: Employee ID
            
        Returns:
            Employee dictionary
            
        Example:
            | ${employee}= | Get Employee By ID | 1 |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            response = self.client.get_employee(int(employee_id))
            self.last_response = response
            
            employee_dict = {
                'id': response.id,
                'name': response.name,
                'email': response.email,
                'department': response.department,
                'age': response.age,
                'salary': response.salary,
                'created_at': response.created_at
            }
            
            self.log_both(f"Retrieved employee: {employee_dict['name']}")
            return employee_dict
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
    def get_all_employees(self):
        """
        Get all employees
        
        Returns:
            List of employee dictionaries
            
        Example:
            | ${employees}= | Get All Employees |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            response = self.client.get_all_employees()
            self.last_response = response
            
            employees_list = []
            for emp in response.employees:
                employees_list.append({
                    'id': emp.id,
                    'name': emp.name,
                    'email': emp.email,
                    'department': emp.department,
                    'age': emp.age,
                    'salary': emp.salary,
                    'created_at': emp.created_at
                })
            
            self.log_both(f"Retrieved {len(employees_list)} employees")
            return employees_list
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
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
            Created employee dictionary
            
        Example:
            | ${employee}= | Create Employee | John Doe | john@company.com | IT | 30 | 70000 |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            response = self.client.create_employee(
                name=name,
                email=email,
                department=department,
                age=int(age),
                salary=float(salary)
            )
            self.last_response = response
            
            employee_dict = {
                'id': response.id,
                'name': response.name,
                'email': response.email,
                'department': response.department,
                'age': response.age,
                'salary': response.salary,
                'created_at': response.created_at
            }
            
            self.log_both(f"Created employee: {employee_dict['name']} (ID: {employee_dict['id']})")
            return employee_dict
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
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
            Updated employee dictionary
            
        Example:
            | ${employee}= | Update Employee | 1 | John Updated | john.new@company.com | IT | 31 | 75000 |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            response = self.client.update_employee(
                employee_id=int(employee_id),
                name=name,
                email=email,
                department=department,
                age=int(age),
                salary=float(salary)
            )
            self.last_response = response
            
            employee_dict = {
                'id': response.id,
                'name': response.name,
                'email': response.email,
                'department': response.department,
                'age': response.age,
                'salary': response.salary,
                'created_at': response.created_at
            }
            
            self.log_both(f"Updated employee: {employee_dict['name']} (ID: {employee_dict['id']})")
            return employee_dict
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
    def delete_employee(self, employee_id):
        """
        Delete an employee
        
        Args:
            employee_id: Employee ID
            
        Returns:
            Delete response dictionary
            
        Example:
            | ${result}= | Delete Employee | 1 |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            response = self.client.delete_employee(int(employee_id))
            self.last_response = response
            
            result = {
                'success': response.success,
                'message': response.message
            }
            
            self.log_both(f"Delete result: {result['message']}")
            return result
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
    def search_employees_by_department(self, department):
        """
        Search employees by department
        
        Args:
            department: Department name
            
        Returns:
            List of employee dictionaries
            
        Example:
            | ${employees}= | Search Employees By Department | Engineering |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            response = self.client.search_by_department(department)
            self.last_response = response
            
            employees_list = []
            for emp in response.employees:
                employees_list.append({
                    'id': emp.id,
                    'name': emp.name,
                    'email': emp.email,
                    'department': emp.department,
                    'age': emp.age,
                    'salary': emp.salary,
                    'created_at': emp.created_at
                })
            
            self.log_both(f"Found {len(employees_list)} employees in {department} department")
            return employees_list
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
    def stream_all_employees(self):
        """
        Stream all employees (server streaming)
        
        Returns:
            List of employee dictionaries
            
        Example:
            | ${employees}= | Stream All Employees |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        try:
            employees_list = []
            for emp in self.client.stream_employees():
                employees_list.append({
                    'id': emp.id,
                    'name': emp.name,
                    'email': emp.email,
                    'department': emp.department,
                    'age': emp.age,
                    'salary': emp.salary,
                    'created_at': emp.created_at
                })
            
            self.log_both(f"Streamed {len(employees_list)} employees")
            return employees_list
            
        except grpc.RpcError as e:
            self.last_error = e
            self.log_both(f"ERROR: {e.code()} - {e.details()}")
            raise
    
    def get_employee_count(self):
        """
        Get total count of employees
        
        Returns:
            Number of employees
            
        Example:
            | ${count}= | Get Employee Count |
        """
        if not self.client:
            raise Exception("Not connected to gRPC server. Call 'Connect To GRPC Server' first.")
        
        response = self.client.get_all_employees()
        count = response.total_count
        self.log_both(f"Total employee count: {count}")
        return count
    
    def employee_should_have_field(self, employee, field_name, expected_value):
        """
        Verify that employee has a field with expected value
        
        Args:
            employee: Employee dictionary
            field_name: Field name to check
            expected_value: Expected value
            
        Example:
            | ${employee}= | Get Employee By ID | 1 |
            | Employee Should Have Field | ${employee} | name | John Doe |
        """
        if field_name not in employee:
            raise AssertionError(f"Employee does not have field '{field_name}'")
        
        actual_value = employee[field_name]
        
        # Convert to same type for comparison
        if isinstance(expected_value, str) and not isinstance(actual_value, str):
            actual_value = str(actual_value)
        
        if actual_value != expected_value:
            raise AssertionError(
                f"Employee field '{field_name}' has value '{actual_value}', expected '{expected_value}'"
            )
        
        self.log_both(f"Employee field '{field_name}' verified: {expected_value}")
    
    def employees_list_should_have_count(self, employees_list, expected_count):
        """
        Verify that employees list has expected count
        
        Args:
            employees_list: List of employees
            expected_count: Expected count
            
        Example:
            | ${employees}= | Get All Employees |
            | Employees List Should Have Count | ${employees} | 5 |
        """
        actual_count = len(employees_list)
        expected_count = int(expected_count)
        
        if actual_count != expected_count:
            raise AssertionError(
                f"Employees list has {actual_count} employees, expected {expected_count}"
            )
        
        self.log_both(f"Employees list count verified: {expected_count}")
