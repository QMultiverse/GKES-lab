"""
Tests for the gRPC server's mutation switches (mutation/mutants.json): off by default, each one changes only what
it says, and unknown or consumer names change nothing.

    .venv\\Scripts\\python.exe -m pytest grpc-service\\tests\\test_mutants.py
"""


import grpc
import pytest

import employee_pb2
import mutants
from employee_server import EmployeeServicer


class Context:
    def __init__(self):
        self.code = None

    def set_code(self, code):
        self.code = code

    def set_details(self, details):
        pass


class Recorder:
    def __init__(self):
        self.events = []

    def publish(self, event_type, employee):
        self.events.append(event_type)


def run(mutant, call):
    """call(servicer, publisher) with mutant switched on."""
    publisher = Recorder()
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(mutants, "ACTIVE", mutant)
        return call(EmployeeServicer(publisher), publisher)


NEW = dict(name="New Person", email="new@company.com", department="Engineering", age=40, salary=90000.0)


def test_only_known_grpc_names_switch_a_mutant_on():
    assert mutants.active({}) is None
    assert mutants.active({"LAB_MUTANT": "none"}) is None
    assert mutants.active({"LAB_MUTANT": "c01-drop-department"}) is None  # the consumer's
    assert mutants.active({"LAB_MUTANT": " g01-search-ignores-department "}) == "g01-search-ignores-department"
    assert len(mutants.known("grpc")) == 12

def test_off_by_default():
    assert mutants.ACTIVE is None

def search(s, _):
    return s.SearchByDepartment(employee_pb2.DepartmentRequest(department="Engineering"), Context())

def test_normal_behaviour():
    found = run(None, search)
    assert (len(found.employees), found.total_count) == (2, 2)

def test_g01_search_ignores_department():
    assert len(run("g01-search-ignores-department", search).employees) == 5

def test_g02_and_g03_get():
    def missing(s, _):
        context = Context()
        s.GetEmployee(employee_pb2.EmployeeRequest(id=999), context)
        return context.code
    assert run(None, missing) == grpc.StatusCode.NOT_FOUND
    assert run("g02-get-missing-internal", missing) == grpc.StatusCode.INTERNAL
    get = lambda s, _: s.GetEmployee(employee_pb2.EmployeeRequest(id=1), Context()).id  # noqa: E731
    assert (run(None, get), run("g03-get-off-by-one", get)) == (1, 2)

def test_g04_g05_g12_create():
    def create_two(s, publisher):
        first = s.CreateEmployee(employee_pb2.CreateEmployeeRequest(**NEW), Context())
        second = s.CreateEmployee(employee_pb2.CreateEmployeeRequest(**NEW), Context())
        return first.id, second.id, first.email, publisher.events[0]
    assert run(None, create_two) == (6, 7, "new@company.com", "employee_created")
    assert run("g04-create-reuses-id", create_two)[:2] == (6, 6)
    assert run("g05-create-drops-email", create_two)[2] == ""
    assert run("g12-create-event-type", create_two)[3] == "employee_added"

def test_g06_g11_update():
    def update(s, publisher):
        result = s.UpdateEmployee(employee_pb2.UpdateEmployeeRequest(id=1, **NEW), Context())
        return result.salary, result.name, publisher.events
    assert run(None, update) == (90000.0, "New Person", ["employee_updated"])
    assert run("g06-update-ignores-salary", update)[:2] == (75000.0, "New Person")
    assert run("g11-no-update-event", update)[2] == []

def test_g07_g08_delete():
    def delete(s, _):
        done = s.DeleteEmployee(employee_pb2.EmployeeRequest(id=1), Context()).success
        missing = s.DeleteEmployee(employee_pb2.EmployeeRequest(id=999), Context()).success
        return done, missing, 1 in s.employees
    assert run(None, delete) == (True, False, False)
    assert run("g07-delete-keeps-employee", delete) == (True, False, True)
    assert run("g08-delete-missing-succeeds", delete) == (True, True, False)

def test_g09_count():
    everyone = lambda s, _: s.GetAllEmployees(employee_pb2.EmptyRequest(), Context())  # noqa: E731
    found = run("g09-count-off-by-one", everyone)
    assert (len(found.employees), found.total_count) == (5, 4)
    assert run("g09-count-off-by-one", search).total_count == 1

def test_g10_stream(monkeypatch):
    monkeypatch.setattr("employee_server.time.sleep", lambda seconds: None)
    ids = lambda s, _: [e.id for e in s.StreamEmployees(employee_pb2.EmptyRequest(), Context())]  # noqa: E731
    assert run(None, ids) == [1, 2, 3, 4, 5]
    assert run("g10-stream-skips-first", ids) == [2, 3, 4, 5]

