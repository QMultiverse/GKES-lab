"""
Tests for the lab secrets file and the Elasticsearch connection options. Files are made in a temporary folder.

    .venv\\Scripts\\python.exe -m unittest discover -s security\\tests -t .
"""

import json
import re
import tempfile
from pathlib import Path

import pytest

from security import clients, lab_secrets

@pytest.fixture
def secrets_path(tmp_path):
    return tmp_path / "sub" / "secrets.json"

def test_creates_every_password(secrets_path):
    summary = lab_secrets.create(secrets_path)
    values = json.loads(secrets_path.read_text(encoding="utf-8"))
    assert set(values) == set(lab_secrets.KEYS)
    assert len(set(values.values())) == len(lab_secrets.KEYS)  # all different
    for value in values.values():
        assert len(value) >= 32
        assert re.search(r"^[A-Za-z0-9_-]+$", value )  # nothing that needs quoting
        assert value not in summary  # never printed

def test_existing_values_are_kept_and_missing_ones_added(secrets_path):
    secrets_path.parent.mkdir(parents=True)
    secrets_path.write_text(json.dumps({"elastic_password": "keep-me"}), encoding="utf-8")
    summary = lab_secrets.create(secrets_path)
    values = json.loads(secrets_path.read_text(encoding="utf-8"))
    assert values["elastic_password"] == "keep-me"
    assert "es_tests_password" in summary
    assert "kept" in lab_secrets.create(secrets_path)

def test_lab_secrets_file_names_the_file(secrets_path, monkeypatch):
    monkeypatch.setenv("LAB_SECRETS_FILE", str(secrets_path))
    assert lab_secrets.secrets_file() == secrets_path
    monkeypatch.delenv("LAB_SECRETS_FILE", raising=None)
    assert lab_secrets.secrets_file() == Path.home() / ".lab" / "secrets.json"


def test_https_with_the_lab_ca_and_the_tests_user(tmp_path, monkeypatch):
    monkeypatch.setenv("ES_TESTS_PASSWORD", "pw")
    monkeypatch.setattr(clients, "CERT_DIR", tmp_path)
    ca = tmp_path / "ca.crt"
    ca.write_text("not used", encoding="utf-8")
    options = clients.elasticsearch_options("localhost", 9200)
    assert options["hosts"] == ["https://localhost:9200"]
    assert options["ca_certs"] == str(ca)
    assert options["basic_auth"] == ("robot-tests", "pw")

def test_without_the_password_the_error_says_what_to_do(monkeypatch):
    monkeypatch.delenv("ES_TESTS_PASSWORD", raising=False)
    with pytest.raises(RuntimeError, match="run.ps1"):
            clients.elasticsearch_options(scheme="http")

def test_plain_http_and_no_credentials_for_the_refusal_tests():
    options = clients.elasticsearch_options(scheme="http", credentials=False)
    assert options["hosts"] == ["http://localhost:9200"]
    assert "basic_auth" not in options
    assert "ca_certs" not in options

def test_a_missing_ca_says_to_make_the_certificates():
    with pytest.raises(FileNotFoundError, match="run.ps1 certs"):
        clients.elasticsearch_options(ca_cert="no-such-ca.crt", credentials=False)


