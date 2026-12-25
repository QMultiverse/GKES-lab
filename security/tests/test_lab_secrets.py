"""
Tests for the lab secrets file and the Elasticsearch connection options. Files are made in a temporary folder.

    .venv\\Scripts\\python.exe -m unittest discover -s security\\tests -t .
"""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from security import clients, lab_secrets


class LabSecretsTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.file = self.dir / "sub" / "secrets.json"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_creates_every_password(self):
        summary = lab_secrets.create(self.file)
        values = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(set(values), set(lab_secrets.KEYS))
        self.assertEqual(len(set(values.values())), len(lab_secrets.KEYS))  # all different
        for value in values.values():
            self.assertGreaterEqual(len(value), 32)
            self.assertRegex(value, r"^[A-Za-z0-9_-]+$")  # nothing that needs quoting
            self.assertNotIn(value, summary)  # never printed

    def test_existing_values_are_kept_and_missing_ones_added(self):
        self.file.parent.mkdir(parents=True)
        self.file.write_text(json.dumps({"elastic_password": "keep-me"}), encoding="utf-8")
        summary = lab_secrets.create(self.file)
        values = json.loads(self.file.read_text(encoding="utf-8"))
        self.assertEqual(values["elastic_password"], "keep-me")
        self.assertIn("es_tests_password", summary)
        self.assertIn("kept", lab_secrets.create(self.file))

    def test_lab_secrets_file_names_the_file(self):
        with mock.patch.dict(os.environ, {"LAB_SECRETS_FILE": str(self.file)}):
            self.assertEqual(lab_secrets.secrets_file(), self.file)
        with mock.patch.dict(os.environ):
            os.environ.pop("LAB_SECRETS_FILE", None)
            self.assertEqual(lab_secrets.secrets_file(), Path.home() / ".lab" / "secrets.json")


class ElasticsearchOptionsTests(unittest.TestCase):
    def test_https_with_the_lab_ca_and_the_tests_user(self):
        with mock.patch.dict(os.environ, {"ES_TESTS_PASSWORD": "pw"}), \
                mock.patch.object(clients, "CERT_DIR", Path(__file__).parent):
            ca = Path(__file__).parent / "ca.crt"
            ca.write_text("not used", encoding="utf-8")
            try:
                options = clients.elasticsearch_options("localhost", 9200)
            finally:
                ca.unlink()
        self.assertEqual(options["hosts"], ["https://localhost:9200"])
        self.assertEqual(options["ca_certs"], str(ca))
        self.assertEqual(options["basic_auth"], ("robot-tests", "pw"))

    def test_without_the_password_the_error_says_what_to_do(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "run.ps1"):
                clients.elasticsearch_options(scheme="http")

    def test_plain_http_and_no_credentials_for_the_refusal_tests(self):
        options = clients.elasticsearch_options(scheme="http", credentials=False)
        self.assertEqual(options["hosts"], ["http://localhost:9200"])
        self.assertNotIn("basic_auth", options)
        self.assertNotIn("ca_certs", options)

    def test_a_missing_ca_says_to_make_the_certificates(self):
        with self.assertRaisesRegex(FileNotFoundError, "run.ps1 certs"):
            clients.elasticsearch_options(ca_cert="no-such-ca.crt", credentials=False)


if __name__ == "__main__":
    unittest.main()
