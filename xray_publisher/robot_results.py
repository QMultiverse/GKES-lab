"""
Reads a Robot Framework output.xml and describes each test for Xray as an automated (unstructured) test:

- definition: the test's file, suite and name, then its top-level keywords (plus [Setup] and [Teardown]) as
  written in the .robot file; it only changes when the test itself changes
- keyword results: each top-level keyword's status in this run, with the failure message or what it logged

Compound blocks (FOR, WHILE, IF, TRY, GROUP) are one line with the keywords inside them indented below,
so the definition stays the same from run to run.
"""

import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from robot.api import ExecutionResult

SEP = "    "  # Robot's own cell separator, so steps read like the .robot source
MAX_ACTUAL_RESULT = 2000
EXPECTED_RESULT = "Passes"

TEST_STATUS = {"PASS": "PASSED", "FAIL": "FAILED", "SKIP": "TODO", "NOT RUN": "TODO"}
STEP_STATUS = {"PASS": "PASSED", "FAIL": "FAILED", "SKIP": "TODO", "NOT RUN": "TODO", "NOT SET": "TODO"}

COMPOUND = {"FOR", "WHILE", "IF/ELSE ROOT", "TRY/EXCEPT ROOT", "GROUP"}
# What Robot writes on a test skipped by "--skip <tag>": "Test skipped using 'es' tag.", "... 'es' and 'kafka' tags.",
# or "... tag pattern(s)." when a pattern has a wildcard or an operator
SKIP_OPTION_MESSAGE = re.compile(r"^Test skipped using '.+' tag( pattern)?s?\.$")
KEYWORDS = {"KEYWORD", "SETUP", "TEARDOWN"}


@dataclass
class Step:
    action: str
    data: str
    result: str = EXPECTED_RESULT

    def definition(self):
        """What Xray stores for the step: compared with the existing test to decide whether to update it."""
        return {"action": self.action, "data": self.data, "result": self.result}


@dataclass
class StepResult:
    status: str            # Xray status, from STEP_STATUS
    actual_result: str
    robot_status: str = "" # Robot's own: PASS, FAIL, SKIP, NOT RUN


@dataclass
class RobotTest:
    name: str
    suite_name: str
    source: str
    robot_id: str          # Robot's id in this output.xml, e.g. s1-s1-t3
    suite_longname: str    # e.g. gRPC service.Grpc Employee Tests
    documentation: str
    tags: list
    status: str            # Xray status, from TEST_STATUS
    message: str
    start: datetime
    end: datetime
    steps: list = field(default_factory=list)
    step_results: list = field(default_factory=list)

    @property
    def identity_label(self):
        """Stable Jira label that ties this Robot test to its Xray Test issue."""
        return identity_label(Path(self.source).stem if self.source else self.suite_name, self.name)

    def key_from_tags(self, project_key):
        """A tag such as SCRUM-25 links the test to its Xray Test explicitly."""
        return key_from_tags(self.tags, project_key)

    @property
    def skipped_by_option(self):
        """Skipped with Robot's --skip option, i.e. because a service it depends on failed its health check:
        the test did not run at all, so it is not published."""
        return self.status == "TODO" and bool(SKIP_OPTION_MESSAGE.match(self.message or ""))

    @property
    def relative_source(self):
        """The .robot file relative to the current folder (the repository root in Jenkins and run.ps1)."""
        if not self.source:
            return ""
        path = Path(self.source)
        try:
            return path.resolve().relative_to(Path.cwd().resolve()).as_posix()
        except ValueError:
            return path.name

    def definition(self):
        """The Xray Test's definition: what the test is and does, independent of any one run."""
        lines = ["Robot Framework test"]
        if self.relative_source:
            lines.append(f"File:  {self.relative_source}")
        lines += [f"Suite: {self.suite_longname}", f"Test:  {self.name}", ""]
        for step in self.steps:
            lines.append(step.action)
            lines += [f"  {line}" for line in step.data.splitlines()]
        return "\n".join(lines)

    def keyword_report(self):
        """One line per top-level keyword with its Robot status, and the message of any that failed."""
        lines = []
        for step, result in zip(self.steps, self.step_results):
            lines.append(f"{result.robot_status or result.status:<7} {step.action}")
            if result.robot_status == "FAIL" and result.actual_result:
                lines += [f"        -> {line}" for line in result.actual_result.splitlines()]
        return "\n".join(lines)


def identity_label(file_stem, test_name):
    """rf-<file>-<test>-<hash>: the same for the same test in the same .robot file, on every machine."""
    readable = f"rf-{_slug(file_stem)}-{_slug(test_name)}"[:120].rstrip("-")
    digest = hashlib.sha1(f"{file_stem}::{test_name}".encode("utf-8")).hexdigest()[:8]
    return f"{readable}-{digest}"


def key_from_tags(tags, project_key):
    pattern = re.compile(rf"^{re.escape(project_key)}-\d+$", re.IGNORECASE)
    keys = [t.upper() for t in tags if pattern.match(t)]
    return keys[0] if keys else None


def read_output(path):
    """All tests in an output.xml, in execution order."""
    result = ExecutionResult(str(path))
    return [_to_robot_test(test) for test in result.suite.all_tests]


def _to_robot_test(test):
    items = []
    if test.setup:
        items.append(("[Setup]", test.setup))
    items.extend((None, item) for item in test.body if _is_step(item))
    if test.teardown:
        items.append(("[Teardown]", test.teardown))

    steps, results = [], []
    for prefix, item in items:
        action, data = _describe(item)
        if prefix:
            action = f"{prefix}{SEP}{action}"
        steps.append(Step(action=action, data=data))
        results.append(StepResult(status=STEP_STATUS.get(item.status, "TODO"), actual_result=_actual_result(item),
                                  robot_status=item.status))

    return RobotTest(
        name=test.name,
        suite_name=test.parent.name if test.parent else "",
        source=str(test.source or ""),
        robot_id=test.id,
        suite_longname=test.parent.full_name if test.parent else "",
        documentation=test.doc or "",
        tags=list(test.tags),
        status=TEST_STATUS.get(test.status, "TODO"),
        message=test.message or "",
        start=_local(test.start_time),
        end=_local(test.end_time),
        steps=steps,
        step_results=results,
    )


def _is_step(item):
    # Messages and parsing errors are not steps
    return getattr(item, "type", None) not in (None, "MESSAGE", "ERROR")


def _describe(item):
    """(action, data) for one top-level body item."""
    kind = item.type
    if kind in KEYWORDS:
        return _keyword_line(item), ""
    if kind in COMPOUND:
        return _header(item), "\n".join(_inner_lines(item))
    return _header(item), ""


def _keyword_line(kw):
    assign = list(kw.assign or ())
    if assign and not assign[-1].endswith("="):
        assign[-1] += "="  # ${x}=    Keyword, as written in the .robot file
    cells = assign + [kw.name or ""] + list(kw.args or ())
    return SEP.join(c for c in cells if c != "")


def _header(item):
    kind = item.type
    if kind in KEYWORDS:
        return _keyword_line(item)
    if kind == "FOR":
        return SEP.join(["FOR", *item.assign, item.flavor, *item.values])
    if kind == "WHILE":
        return SEP.join(c for c in ["WHILE", item.condition or "", *_while_options(item)] if c)
    if kind == "IF/ELSE ROOT":
        first = item.body[0] if item.body else None
        return SEP.join(c for c in ["IF", first.condition if first else ""] if c)
    if kind == "TRY/EXCEPT ROOT":
        return "TRY"
    if kind == "GROUP":
        return SEP.join(c for c in ["GROUP", item.name or ""] if c)
    if kind == "VAR":
        return SEP.join(["VAR", item.name, *item.value])
    if kind == "RETURN":
        return SEP.join(["RETURN", *item.values])
    if kind in ("BREAK", "CONTINUE"):
        return kind
    if kind in ("IF", "ELSE IF"):
        return SEP.join(c for c in [kind, item.condition or ""] if c)
    if kind == "EXCEPT":
        return SEP.join(["EXCEPT", *item.patterns])
    return kind or type(item).__name__


def _while_options(item):
    return [f"limit={item.limit}"] if getattr(item, "limit", None) else []


def _inner_lines(item, depth=1):
    """The lines inside a compound block for the step data, indented two spaces per level.
    The block's own header is the step action (or the line before these, when nested)."""
    kind = item.type
    if kind in ("FOR", "WHILE"):
        # Every iteration has the same body: list the first (Robot records a NOT RUN one if the loop never ran)
        iterations = [i for i in item.body if getattr(i, "type", None) == "ITERATION"]
        return _body_lines(iterations[0].body if iterations else [], depth)
    if kind in ("IF/ELSE ROOT", "TRY/EXCEPT ROOT"):
        lines = []
        branches = [b for b in item.body if _is_step(b)]
        for i, branch in enumerate(branches):
            if i > 0:  # ELSE IF / ELSE / EXCEPT / FINALLY, level with the block's header
                lines.append("  " * (depth - 1) + _header(branch))
            lines += _body_lines(branch.body, depth)
        return lines
    if kind == "GROUP":
        return _body_lines(item.body, depth)
    return []


def _body_lines(body, depth):
    lines = []
    for child in body:
        if not _is_step(child):
            continue
        lines.append("  " * depth + _header(child))
        if child.type in COMPOUND:
            lines += _inner_lines(child, depth + 1)
    return lines


def _actual_result(item):
    """Failure message for a failed step, otherwise what the step logged."""
    if item.status == "FAIL":
        text = getattr(item, "message", "") or _messages(item, levels=("FAIL", "ERROR"))
    elif item.status in ("NOT RUN", "SKIP"):
        text = getattr(item, "message", "") or "Not run"
    else:
        text = _messages(item, levels=("INFO", "WARN"))
    text = text.strip()
    return text if len(text) <= MAX_ACTUAL_RESULT else text[: MAX_ACTUAL_RESULT - 3] + "..."


def _messages(item, levels):
    found = []

    def walk(node):
        for child in getattr(node, "body", ()) or ():
            if getattr(child, "type", None) == "MESSAGE":
                if child.level in levels and child.message:
                    found.append(child.message)
            else:
                walk(child)
        for extra in ("setup", "teardown"):
            sub = getattr(node, extra, None)
            if sub:
                walk(sub)

    walk(item)
    return "\n".join(found)


def _local(value):
    """Robot timestamps are local time without a zone: attach the machine's offset for Xray."""
    if value is None:
        return None
    return value.astimezone() if value.tzinfo is None else value


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
