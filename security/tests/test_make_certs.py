"""
Tests for the lab certificate script. Certificates are made in a temporary folder.

    .venv\\Scripts\\python.exe -m pytest security\\tests\\test_make_certs.py
"""

import datetime
import ipaddress
import shutil
from pathlib import Path
import pytest
from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from security import make_certs


def load(path):
    return x509.load_pem_x509_certificate(Path(path).read_bytes())


@pytest.fixture(scope="module")
def made(tmp_path_factory):
    out = tmp_path_factory.mktemp("made") / "certs"
    return out, make_certs.make_all(out)

@pytest.fixture(scope="module")
def out(made):
    return made[0]

@pytest.fixture
def fresh(tmp_path):
   folder = tmp_path / "certs"
   make_certs.make_all(folder)
   return folder, (folder / "ca.crt").read_bytes()

def test_all_files_are_made(made):
    out, summary = made
    for f in make_certs.expected_files(out):
        assert f.exists(), f
    assert "Certificates made" in summary

def test_ca_is_a_ca(out):
    ca = load(out / "ca.crt")
    assert ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca

def test_certificates_are_signed_by_the_lab_ca(out):
    ca = load(out / "ca.crt")
    for name in make_certs.CERTS:
        cert = load(out / f"{name}.crt")
        cert.verify_directly_issued_by(ca)  # raises if not
        assert not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        assert cert.subject.get_attributes_for_oid(NameOID.COMMON_NAME)[0].value == name

def test_server_certificate_names_and_usage(out):
    cert = load(out / "grpc-server.crt")
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["localhost"]
    assert names.get_values_for_type(x509.IPAddress) == [ipaddress.ip_address("127.0.0.1"), ipaddress.ip_address("::1")]
    usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(usage) == [ExtendedKeyUsageOID.SERVER_AUTH]

def test_client_certificate_usage(out):
    usage = load(out / "robot-tests.crt").extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert list(usage) == [ExtendedKeyUsageOID.CLIENT_AUTH]

def test_kafka_certificate_is_server_and_client(out):
    # The broker serves it and also connects to it (controller, inter-broker) with it
    cert = load(out / "kafka.crt")
    usage = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
    assert set(usage) == {ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH}
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert names.get_values_for_type(x509.DNSName) == ["kafka", "localhost"]

def test_pem_files_hold_the_key_then_the_certificate(out):
    # What Kafka and its Java clients read (ssl.keystore.type=PEM)
    for name in make_certs.CERTS:
        pem = (out / f"{name}.pem").read_bytes()
        assert pem == (out / f"{name}.key").read_bytes() + (out / f"{name}.crt").read_bytes()

def test_keys_are_pkcs8_and_match_their_certificates(out):
    for name in make_certs.CERTS:
        pem = (out / f"{name}.key").read_bytes()
        assert pem.startswith(b"-----BEGIN PRIVATE KEY-----"), name  # PKCS#8, unencrypted
        key = serialization.load_pem_private_key(pem, password=None)
        assert key.public_key().public_numbers() == load(out / f"{name}.crt").public_key().public_numbers()

def test_untrusted_client_is_not_signed_by_the_lab_ca(out):
    ca = load(out / "ca.crt")
    untrusted = load(out / "untrusted" / "robot-tests.crt")
    with pytest.raises(Exception):
        untrusted.verify_directly_issued_by(ca)
    untrusted.verify_directly_issued_by(load(out / "untrusted" / "ca.crt"))
    assert not (out / "untrusted" / "ca.key").exists()  # that CA's key is thrown away

def test_validity(out):
    cert = load(out / "grpc-server.crt")
    days = (cert.not_valid_after_utc - datetime.datetime.now(datetime.timezone.utc)).days
    assert days in (make_certs.CERT_DAYS - 1, make_certs.CERT_DAYS)

def test_valid_certificates_are_kept(fresh):
    folder, first = fresh
    assert "kept" in make_certs.make_all(folder)
    assert (folder / "ca.crt").read_bytes() == first


def test_renew_makes_new_ones(fresh):
    folder, first = fresh
    assert "renew requested" in make_certs.make_all(folder, renew=True)
    assert (folder / "ca.crt").read_bytes() != first

def test_a_missing_file_makes_all_again(fresh):
    folder, first = fresh
    (folder / "robot-tests.key").unlink()
    assert "robot-tests.key is missing" in make_certs.make_all(folder)
    assert (folder / "ca.crt").read_bytes() != first
    load(folder / "grpc-server.crt").verify_directly_issued_by(load(folder / "ca.crt"))

def test_expiring_certificates_are_made_again(fresh, monkeypatch):
    folder, _ = fresh
    later = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=make_certs.CERT_DAYS - 10)
    monkeypatch.setattr(make_certs, "_now", lambda: later)
    assert "expires on" in make_certs.still_valid(folder)

def test_a_certificate_from_another_ca_makes_all_again(fresh, tmp_path):
    folder, _ = fresh
    other = tmp_path / "other"
    make_certs.make_all(other)
    shutil.copy(other / "grpc-server.crt", folder / "grpc-server.crt")
    assert "cannot be checked" in make_certs.still_valid(folder)


