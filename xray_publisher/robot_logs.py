"""
Robot Framework log.html pages for single tests, carried in the Xray results import as each test run's evidence.

Each one is a normal Robot log (Robot's own log writer), made from the run's output.xml with every other test
removed, so it opens the same way as the full log.html but shows only that test. The page is built in memory:
on Windows, reading a freshly written HTML file back costs over a second while the antivirus scans it.
"""

import io

from robot.api import ExecutionResult, ResultVisitor
from robot.conf import RebotSettings
from robot.htmldata import LOG
from robot.reporting.logreportwriters import LogWriter
from robot.reporting.resultwriter import Results


class _KeepOnly(ResultVisitor):
    def __init__(self, test_id):
        self.test_id = test_id

    def start_suite(self, suite):
        suite.tests = [t for t in suite.tests if t.id == self.test_id]


class _Page(io.StringIO):
    """Robot's log writer closes the stream it writes to: keep the text."""
    text = ""

    def close(self):
        self.text = self.getvalue()
        super().close()


def single_test_log(output_xml, test_id):
    """The log.html of one test (Robot id such as s1-s1-t3) in output_xml, as text."""
    result = ExecutionResult(str(output_xml))
    result.suite.visit(_KeepOnly(test_id))
    result.suite.remove_empty_suites()
    if result.suite.test_count != 1:
        raise ValueError(f"Test {test_id} not found in {output_xml}")
    settings = RebotSettings()
    js_result = Results(settings, result).js_result
    page = _Page()
    # Robot's writer takes an open stream in place of a path (its own unit tests use this)
    LogWriter(js_result)._write_file(page, dict(settings.log_config, minLevel=js_result.min_level), LOG)
    return page.text
