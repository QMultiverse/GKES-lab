"""
Adds each Robot test's Xray key as a tag in its .robot file, so the link is visible in the test itself:

    TC001: Verify GRPC Server Connection
        [Tags]    SCRUM-20    smoke    connection

Keys are looked up in Xray by the identity label the publisher gives every test it creates
(rf-<file>-<test>-<hash>); this only reads from Xray. Tests that already have a key tag are left alone,
and so are tests Xray does not have yet (the next Jenkins build creates them).
"""

import io
from dataclasses import dataclass
from pathlib import Path

from robot.api.parsing import ModelTransformer, Tags, Token, get_model

from .robot_results import identity_label, key_from_tags

CHUNK = 50


@dataclass
class TagChange:
    test: str
    key: str


def robot_tests(robot_file, project_key):
    """(test name, identity label, existing key tag or None) for every test in a .robot file."""
    model = get_model(str(robot_file))
    stem = Path(robot_file).stem
    found = []
    for section in model.sections:
        for test in getattr(section, "body", []):
            if type(test).__name__ != "TestCase":
                continue
            tags = [v for stmt in test.body if isinstance(stmt, Tags) for v in stmt.values]
            found.append((test.name, identity_label(stem, test.name), key_from_tags(tags, project_key)))
    return found


def keys_by_label(client, project_key, labels):
    """{identity label: Xray key} for the labels Xray has."""
    found = {}
    for i in range(0, len(labels), CHUNK):
        chunk = labels[i:i + CHUNK]
        quoted = ", ".join(f'"{v}"' for v in chunk)
        for test in client.find_tests(f'project = "{project_key}" AND labels in ({quoted})'):
            for label in test["jira"].get("labels") or []:
                if label in chunk:
                    found.setdefault(label, test["jira"]["key"])
    return found


def add_key_tags(robot_file, keys_by_test):
    """Add keys_by_test {test name: key} as the first tag of those tests, and save the file.
    Returns the TagChanges made."""
    robot_file = Path(robot_file)
    eol = "\r\n" if b"\r\n" in robot_file.read_bytes() else "\n"  # keep the file's line endings
    model = get_model(str(robot_file))  # the parser gives every line a plain \n
    adder = _AddKeyTag(keys_by_test)
    adder.visit(model)
    if adder.changes:
        text = io.StringIO()
        model.save(text)
        robot_file.write_bytes(text.getvalue().replace("\n", eol).encode("utf-8"))
    return adder.changes


class _AddKeyTag(ModelTransformer):
    def __init__(self, keys_by_test):
        self.keys_by_test = keys_by_test
        self.changes = []

    def visit_TestCase(self, node):
        key = self.keys_by_test.get(node.name)
        if not key:
            return node
        for stmt in node.body:
            if isinstance(stmt, Tags):
                if key in stmt.values:
                    return node
                tokens = list(stmt.tokens)
                at = next(i for i, t in enumerate(tokens) if t.type == Token.TAGS) + 1
                tokens[at:at] = [Token(Token.SEPARATOR, "    "), Token(Token.ARGUMENT, key)]
                stmt.tokens = tuple(tokens)
                break
        else:
            # No [Tags] yet: add one after the [Documentation], or as the test's first line
            position = 0
            for i, stmt in enumerate(node.body):
                if type(stmt).__name__ == "Documentation":
                    position = i + 1
            node.body.insert(position, Tags.from_params([key]))
        self.changes.append(TagChange(node.name, key))
        return node
