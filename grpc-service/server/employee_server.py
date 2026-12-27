"""
gRPC Employee Service Server
Implements the EmployeeService defined in employee.proto

Secured with mutual TLS (mTLS): the server shows its certificate (grpc-server) and accepts only clients that show
a certificate signed by the lab CA. There is no plain-text port. The certificates are in certs/ (".\\run.ps1 certs"
makes them; LAB_CERT_DIR points elsewhere).
"""

import grpc
from concurrent import futures
import logging
import sys
import os
from datetime import datetime, timezone
import threading
import time
from pathlib import Path

# Add generated directory to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'generated'))

import employee_pb2
import employee_pb2_grpc

import faults
import grpc_metrics
import mutants
from kafka_publisher import NullPublisher, create_publisher
from mutants import on as mutant

CERT_DIR = Path(os.environ.get('LAB_CERT_DIR') or Path(__file__).resolve().parents[2] / 'certs')


def server_credentials(cert_dir=CERT_DIR):
    """mTLS: the server's certificate and key, and the lab CA that client certificates must be signed by."""
    cert_dir = Path(cert_dir)
    files = [cert_dir / 'grpc-server.key', cert_dir / 'grpc-server.crt', cert_dir / 'ca.crt']
    missing = [str(f) for f in files if not f.exists()]
    if missing:
        raise SystemExit(f"Certificate files missing: {', '.join(missing)}. Run .\\run.ps1 certs first.")
    key, cert, ca = (f.read_bytes() for f in files)
    return grpc.ssl_server_credentials([(key, cert)], root_certificates=ca, require_client_auth=True)


class EmployeeServicer(employee_pb2_grpc.EmployeeServiceServicer):
    """Implementation of EmployeeService"""
    
    def __init__(self, publisher=None):
        # Publishes create/update/delete events to Kafka when configured (see kafka_publisher.py)
        self.publisher = publisher or NullPublisher()
        # In-memory employee database
        self.employees = {
            1: {
                'id': 1,
                'name': 'John Doe',
                'email': 'john.doe@company.com',
                'department': 'Engineering',
                'age': 30,
                'salary': 75000.0,
                'created_at': '2020-01-15T00:00:00Z'
            },
            2: {
                'id': 2,
                'name': 'Jane Smith',
                'email': 'jane.smith@company.com',
                'department': 'Marketing',
                'age': 28,
                'salary': 65000.0,
                'created_at': '2021-03-20T00:00:00Z'
            },
            3: {
                'id': 3,
                'name': 'Bob Johnson',
                'email': 'bob.johnson@company.com',
                'department': 'Sales',
                'age': 35,
                'salary': 70000.0,
                'created_at': '2019-06-10T00:00:00Z'
            },
            4: {
                'id': 4,
                'name': 'Alice Williams',
                'email': 'alice.williams@company.com',
                'department': 'Engineering',
                'age': 32,
                'salary': 80000.0,
                'created_at': '2020-11-05T00:00:00Z'
            },
            5: {
                'id': 5,
                'name': 'Charlie Brown',
                'email': 'charlie.brown@company.com',
                'department': 'HR',
                'age': 29,
                'salary': 60000.0,
                'created_at': '2022-02-14T00:00:00Z'
            }
        }
        self.next_id = 6
        # gRPC serves requests on several threads at once: every read and change of the employees (and next_id)
        # happens under this lock. Readers take a copy, so a stream never iterates while another request changes
        # the dict, and two creates never get the same id. Kafka publishing happens outside the lock.
        self._lock = threading.Lock()

    def _snapshot(self):
        """A copy of all employees, safe to use while other requests change them."""
        with self._lock:
            return [dict(emp) for emp in self.employees.values()]
    
    def GetEmployee(self, request, context):
        """Get a single employee by ID"""
        print(f"GetEmployee called with ID: {request.id}")
        
        with self._lock:
            emp = dict(self.employees[request.id]) if request.id in self.employees else None
            if mutant('g03-get-off-by-one') and emp is not None and request.id + 1 in self.employees:
                emp = dict(self.employees[request.id + 1])
        if emp is None:
            context.set_code(grpc.StatusCode.INTERNAL if mutant('g02-get-missing-internal')
                             else grpc.StatusCode.NOT_FOUND)
            context.set_details(f'Employee with ID {request.id} not found')
            return employee_pb2.EmployeeResponse()
        
        return employee_pb2.EmployeeResponse(**emp)
    
    def GetAllEmployees(self, request, context):
        """Get all employees"""
        print("GetAllEmployees called")
        
        employees_list = [
            employee_pb2.EmployeeResponse(**emp)
            for emp in self._snapshot()
        ]
        
        return employee_pb2.EmployeeListResponse(
            employees=employees_list,
            total_count=len(employees_list) - (1 if mutant('g09-count-off-by-one') else 0)
        )
    
    def CreateEmployee(self, request, context):
        """Create a new employee"""
        print(f"CreateEmployee called: {request.name}")
        
        with self._lock:
            employee_id = self.next_id
            if not mutant('g04-create-reuses-id'):
                self.next_id += 1
            new_employee = {
                'id': employee_id,
                'name': request.name,
                'email': '' if mutant('g05-create-drops-email') else request.email,
                'department': request.department,
                'age': request.age,
                'salary': request.salary,
                'created_at': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
            }
            self.employees[employee_id] = new_employee
            new_employee = dict(new_employee)
        
        self.publisher.publish('employee_added' if mutant('g12-create-event-type') else 'employee_created',
                               new_employee)
        
        return employee_pb2.EmployeeResponse(**new_employee)
    
    def UpdateEmployee(self, request, context):
        """Update an existing employee"""
        print(f"UpdateEmployee called with ID: {request.id}")
        
        with self._lock:
            if request.id in self.employees:
                self.employees[request.id].update({
                    'name': request.name,
                    'email': request.email,
                    'department': request.department,
                    'age': request.age,
                    **({} if mutant('g06-update-ignores-salary') else {'salary': request.salary})
                })
                updated = dict(self.employees[request.id])
            else:
                updated = None
        if updated is None:
            context.set_code(grpc.StatusCode.NOT_FOUND)
            context.set_details(f'Employee with ID {request.id} not found')
            return employee_pb2.EmployeeResponse()
        
        if not mutant('g11-no-update-event'):
            self.publisher.publish('employee_updated', updated)
        return employee_pb2.EmployeeResponse(**updated)
    
    def DeleteEmployee(self, request, context):
        """Delete an employee"""
        print(f"DeleteEmployee called with ID: {request.id}")
        
        with self._lock:
            if mutant('g07-delete-keeps-employee'):
                deleted = dict(self.employees[request.id]) if request.id in self.employees else None
            else:
                deleted = self.employees.pop(request.id, None)
        if deleted is None:
            return employee_pb2.DeleteResponse(
                success=mutant('g08-delete-missing-succeeds'),
                message=f'Employee with ID {request.id} not found'
            )
        
        self.publisher.publish('employee_deleted', deleted)
        
        return employee_pb2.DeleteResponse(
            success=True,
            message=f'Employee with ID {request.id} deleted successfully'
        )
    
    def SearchByDepartment(self, request, context):
        """Search employees by department"""
        print(f"SearchByDepartment called: {request.department}")
        
        matching_employees = [
            employee_pb2.EmployeeResponse(**emp)
            for emp in self._snapshot()
            if emp['department'] == request.department or mutant('g01-search-ignores-department')
        ]
        
        return employee_pb2.EmployeeListResponse(
            employees=matching_employees,
            total_count=len(matching_employees) - (1 if mutant('g09-count-off-by-one') else 0)
        )
    
    def StreamEmployees(self, request, context):
        """Stream all employees (server streaming)"""
        print("StreamEmployees called")
        
        # From a copy: employees created or deleted during the stream do not break it
        for emp in self._snapshot()[1 if mutant('g10-stream-skips-first') else 0:]:
            yield employee_pb2.EmployeeResponse(**emp)
            time.sleep(0.1)  # Simulate streaming delay


def serve(port=None):
    """Start the gRPC server (port from GRPC_PORT, default 50051)"""
    port = port or int(os.environ.get('GRPC_PORT', '50051'))
    publisher = create_publisher()
    # Every call is counted and timed for Prometheus (grpc_metrics.py; served on 127.0.0.1:9464)
    # The chaos benchmark's grpc-slow fault (LAB_FAULT) waits inside the metrics, so the metrics see it
    slow = faults.delay_ms()
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10),
                         interceptors=[grpc_metrics.MetricsInterceptor()]
                         + ([faults.SlowInterceptor(slow)] if slow else []))
    employee_pb2_grpc.add_EmployeeServiceServicer_to_server(
        EmployeeServicer(publisher), server
    )
    
    server_address = f'[::]:{port}'
    server.add_secure_port(server_address, server_credentials())
    
    metrics_port = grpc_metrics.start_endpoint()
    if slow:
        print(f'WARNING: fault grpc-slow is switched on (LAB_FAULT): {slow:g} ms on every call, for the chaos '
              'benchmark only')
    if mutants.ACTIVE:
        print(f'WARNING: mutant {mutants.ACTIVE} is switched on (LAB_MUTANT): this server has a deliberate bug, '
              'for a mutation run only')
    print(f'Starting gRPC server on {server_address} (mTLS, certificates from {CERT_DIR}); metrics: '
          f'{f"http://127.0.0.1:{metrics_port}/metrics" if metrics_port else "off"}')
    server.start()
    print('Server started successfully!')
    
    try:
        server.wait_for_termination()
    except KeyboardInterrupt:
        print('\nShutting down server...')
        server.stop(0)
    finally:
        publisher.close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    serve()
