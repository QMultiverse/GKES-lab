"""
Tests for the lab certificate script. Certificates are made in a temporary folder.

    .venv\\Scripts\\python.exe -m unittest discover -s security\\tests -t .
"""

import datetime
import ipaddress
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from security import make_certs


def load(path):
    return x509.load_pem_x509_certificate(Path(path).read_bytes())


class MakeCertsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.out = cls.dir / "certs"
        cls.summary = make_certs.make_all(cls.out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def test_all_files_are_made(self):
        for f in make_certs.expected_files(self.out):
            self.assertTrue(f.exists(), f)
        self.assertIn("Certificates made", self.summary)

    def test_ca_is_a_ca(self):
        ca = load(self.out / "ca.crt")
        self.assertTrue(ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)

    def test_certificates_are_signed_by_the_lab_ca(self):
        ca = load(self.out / "ca.crt")
        for name in make_certs.CERTS:
            cert = load(self.out / f"{name}.crt")
            cert.verify_directly_issued_by(ca)  # raises if not
            self.assertFalse(cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
            self.assertEqual(cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value, name)

    def test_server_certificate_names_and_usage(self):
        cert = load(self.out / "grpc-server.crt")
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(names.get_values_for_type(x509.DNSName), ["localhost"])
        self.assertEqual(names.get_values_for_type(x509.IPAddress),
                         [ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")])
        usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        self.assertEqual(list(usage), [ExtendedKeyUsageOID.SERVER_AUTH])

    def test_client_certificate_usage(self):
        usage = load(self.out / "robot-tests.crt").extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        self.assertEqual(list(usage), [ExtendedKeyUsageOID.CLIENT_AUTH])

    def test_kafka_certificate_is_server_and_client(self):
        # The broker serves it and also connects to itself (controller, inter-broker) with it
        cert = load(self.out / "kafka.crt")
        usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        self.assertEqual(set(usage), {ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH})
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        self.assertEqual(names.get_values_for_type(x509.DNSName), ["kafka", "localhost"])

    def test_pem_files_hold_the_key_then_the_certificate(self):
        # What Kafka and its Java clients read (ssl.keystore.type=PEM)
        for name in make_certs.CERTS:
            pem = (self.out / f"{name}.pem").read_bytes()
            self.assertEqual(pem, (self.out / f"{name}.key").read_bytes() + (self.out / f"{name}.crt").read_bytes())

    def test_keys_are_pkcs8_and_match_their_certificates(self):
        for name in make_certs.CERTS:
            pem = (self.out / f"{name}.key").read_bytes()
            self.assertTrue(pem.startswith(b"-----BEGIN PRIVATE KEY-----"), name)  # PKCS#8, unencrypted
            key = serialization.load_pem_private_key(pem, password=None)
            self.assertEqual(key.public_key().public_numbers(),
                             load(self.out / f"{name}.crt").public_key().public_numbers())

    def test_untrusted_client_is_not_signed_by_the_lab_ca(self):
        ca = load(self.out / "ca.crt")
        untrusted = load(self.out / "untrusted" / "robot-tests.crt")
        with self.assertRaises(Exception):
            untrusted.verify_directly_issued_by(ca)
        untrusted.verify_directly_issued_by(load(self.out / "untrusted" / "ca.crt"))
        self.assertFalse((self.out / "untrusted" / "ca.key").exists())  # that CA's key is thrown away

    def test_validity(self):
        cert = load(self.out / "grpc-server.crt")
        days = (cert.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc)).days
        self.assertIn(days, (make_certs.CERT_DAYS - 1, make_certs.CERT_DAYS))


class RenewTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.out = self.dir / "certs"
        make_certs.make_all(self.out)
        self.first = (self.out / "ca.crt").read_bytes()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def test_valid_certificates_are_kept(self):
        self.assertIn("kept", make_certs.make_all(self.out))
        self.assertEqual((self.out / "ca.crt").read_bytes(), self.first)

    def test_renew_makes_new_ones(self):
        self.assertIn("renew requested", make_certs.make_all(self.out, renew=True))
        self.assertNotEqual((self.out / "ca.crt").read_bytes(), self.first)

    def test_a_missing_file_makes_all_again(self):
        (self.out / "robot-tests.key").unlink()
        self.assertIn("robot-tests.key is missing", make_certs.make_all(self.out))
        self.assertNotEqual((self.out / "ca.crt").read_bytes(), self.first)
        load(self.out / "grpc-server.crt").verify_directly_issued_by(load(self.out / "ca.crt"))

    def test_expiring_certificates_are_made_again(self):
        later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=make_certs.CERT_DAYS - 10)
        with mock.patch.object(make_certs, "_now", return_value=later):
            self.assertIn("expires on", make_certs.still_valid(self.out))

    def test_a_certificate_from_another_ca_makes_all_again(self):
        other = self.dir / "other"
        make_certs.make_all(other)
        shutil.copy(other / "grpc-server.crt", self.out / "grpc-server.crt")
        self.assertIn("cannot be checked", make_certs.still_valid(self.out))


if __name__ == "__main__":
    unittest.main()
