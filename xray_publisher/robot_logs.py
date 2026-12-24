"""
Robot Framework log.html files for single tests, attached to each test's run in Xray as evidence.

Each one is a normal Robot log (Robot's own ResultWriter), made from the run's output.xml with every other
test removed, so it opens the same way as the full log.html but shows only that test.
"""

from pathlib import Path

from robot.api import ExecutionResult, ResultVisitor
from robot.output import LOGGER
from robot.reporting import ResultWriter


class _KeepOnly(ResultVisitor):
    def __init__(self, test_id):
        self.test_id = test_id

    def start_suite(self, suite):
        suite.tests = [t for t in suite.tests if t.id == self.test_id]


def single_test_log(output_xml, test_id, path):
    """Write the log of one test (Robot id such as s1-s1-t3) in output_xml to path. Returns path."""
    result = ExecutionResult(str(output_xml))
    result.suite.visit(_KeepOnly(test_id))
    result.suite.remove_empty_suites()
    if result.suite.test_count != 1:
        raise ValueError(f"Test {test_id} not found in {output_xml}")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    LOGGER.unregister_console_logger()  # Robot would print "Log: <path>" for every file
    ResultWriter(result).write_results(log=str(path), report=None, output=None, xunit=None)
    return path
