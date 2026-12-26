"""
Creates the lab's certificates: one lab certificate authority (CA) and, signed by it, a certificate for each
server and client. Run through ".\\run.ps1 certs" (".\\run.ps1 certs renew" to make new ones).

    python -m security.make_certs [--out certs] [--renew]

Everything goes into certs/ (git-ignored; never commit it), in PEM format, which Python, gRPC, Kafka and Java read
directly:

    certs/ca.crt                    the lab CA: every client and server trusts certificates signed by it
    certs/ca.key                    the CA's private key: only this script uses it
    certs/<name>.crt, <name>.key    a server or client certificate and its private key (PKCS#8)
    certs/<name>.pem                the key and certificate in one file: what Kafka and its Java clients read
    certs/untrusted/...             a second CA and a client certificate from it, for the tests showing that
                                    certificates the lab CA did not sign are refused

Existing certificates are kept while they are complete and valid for another RENEW_BEFORE_DAYS days, so this is
cheap to run before every start; anything missing or expiring means all of them are made again.
"""

import argparse
import datetime
import ipaddress
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

DEFAULT_OUT = Path(__file__).resolve().parent.parent / "certs"
CA_DAYS = 730
CERT_DAYS = 365
RENEW_BEFORE_DAYS = 30
ORGANISATION = "GKES lab"

# The certificates signed by the lab CA. Servers list the names clients use to reach them (checked by every
# client); clients are identified by their common name, which Kafka also uses as the user its permissions name.
CERTS = {
    "grpc-server": {"kind": "server", "dns": ["localhost"], "ips": ["127.0.0.1", "::1"]},
    # Elasticsearch and Kafka: their container name for the containers, localhost for the Robot tests
    "elasticsearch": {"kind": "server", "dns": ["elasticsearch", "localhost"], "ips": ["127.0.0.1", "::1"]},
    # Kafka's broker also connects to itself (controller, other listener) with this certificate: both uses
    "kafka": {"kind": "both", "dns": ["kafka", "localhost"], "ips": ["127.0.0.1", "::1"]},
    "robot-tests": {"kind": "client"},
    "kafka-consumer": {"kind": "client"},   # the Java consumer
    "grpc-service": {"kind": "client"},     # the gRPC service publishing its events to Kafka
    "kafka-admin": {"kind": "client"},      # kafka-init (topics, permissions), the health check, Kafka UI
    "metrics": {"kind": "client"},          # kafka-exporter (observability): may only describe topics and the group
}
UNTRUSTED_DIR = "untrusted"
UNTRUSTED_CLIENT = "robot-tests"


def _now():
    return datetime.datetime.now(datetime.timezone.utc)


def _new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _name(common_name):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, ORGANISATION),
                      x509.NameAttribute(NameOID.COMMON_NAME, common_name)])


def make_ca(common_name):
    """A self-signed CA certificate and its key."""
    key = _new_key()
    name = _name(common_name)
    now = _now()
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(days=CA_DAYS))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True,
                                         content_commitment=False, key_encipherment=False, data_encipherment=False,
                                         key_agreement=False, encipher_only=False, decipher_only=False),
                           critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    return cert, key


def make_cert(common_name, spec, ca_cert, ca_key):
    """A server or client certificate signed by the CA, and its key."""
    key = _new_key()
    now = _now()
    usage = {"server": [ExtendedKeyUsageOID.SERVER_AUTH], "client": [ExtendedKeyUsageOID.CLIENT_AUTH],
             "both": [ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH]}[spec["kind"]]
    builder = (x509.CertificateBuilder()
               .subject_name(_name(common_name)).issuer_name(ca_cert.subject)
               .public_key(key.public_key())
               .serial_number(x509.random_serial_number())
               .not_valid_before(now - datetime.timedelta(minutes=5))
               .not_valid_after(now + datetime.timedelta(days=CERT_DAYS))
               .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
               .add_extension(x509.KeyUsage(digital_signature=True, key_encipherment=True, key_cert_sign=False,
                                            crl_sign=False, content_commitment=False, data_encipherment=False,
                                            key_agreement=False, encipher_only=False, decipher_only=False),
                              critical=True)
               .add_extension(x509.ExtendedKeyUsage(usage), critical=False)
               .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
               .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
                              critical=False))
    names = [x509.DNSName(d) for d in spec.get("dns", [])] + \
            [x509.IPAddress(ipaddress.ip_address(i)) for i in spec.get("ips", [])]
    if names:
        builder = builder.add_extension(x509.SubjectAlternativeName(names), critical=False)
    return builder.sign(ca_key, hashes.SHA256()), key


def _write(folder, name, cert, key):
    folder.mkdir(parents=True, exist_ok=True)
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    (folder / f"{name}.crt").write_bytes(cert_pem)
    (folder / f"{name}.key").write_bytes(key_pem)
    if name != "ca":
        (folder / f"{name}.pem").write_bytes(key_pem + cert_pem)


def expected_files(out):
    files = [out / "ca.crt", out / "ca.key"]
    for name in CERTS:
        files += [out / f"{name}.crt", out / f"{name}.key", out / f"{name}.pem"]
    untrusted = out / UNTRUSTED_DIR
    files += [untrusted / "ca.crt", untrusted / f"{UNTRUSTED_CLIENT}.crt", untrusted / f"{UNTRUSTED_CLIENT}.key",
              untrusted / f"{UNTRUSTED_CLIENT}.pem"]
    return files


def still_valid(out):
    """Why the certificates in out must be made again, or None when they are complete and valid long enough."""
    missing = [f for f in expected_files(out) if not f.exists()]
    if missing:
        return f"{missing[0].relative_to(out)} is missing"
    try:
        ca = x509.load_pem_x509_certificate((out / "ca.crt").read_bytes())
        limit = _now() + datetime.timedelta(days=RENEW_BEFORE_DAYS)
        for f in [f for f in expected_files(out) if f.suffix == ".crt"]:
            cert = x509.load_pem_x509_certificate(f.read_bytes())
            if cert.not_valid_after_utc < limit:
                return f"{f.relative_to(out)} expires on {cert.not_valid_after_utc:%Y-%m-%d}"
            if f.parent == out and f.name != "ca.crt":
                cert.verify_directly_issued_by(ca)  # a certificate left over from another CA
        known = {f.stem for f in out.glob("*.crt")} - {"ca"}
        if known != set(CERTS):
            return "the list of certificates changed"
    except Exception as e:  # unreadable or not signed by this CA
        return f"the certificates cannot be checked ({e})"
    return None


def make_all(out, renew=False):
    """Makes the certificates in out unless they are still valid. Returns a one-line summary."""
    out = Path(out)
    reason = "renew requested" if renew else still_valid(out)
    if reason is None:
        return f"Certificates in {out} are valid: kept"
    for old in [f for f in out.glob("*") if f.suffix in (".crt", ".key", ".pem")] + list((out / UNTRUSTED_DIR).glob("*")):
        old.unlink()
    ca_cert, ca_key = make_ca(f"{ORGANISATION} CA")
    _write(out, "ca", ca_cert, ca_key)
    for name, spec in CERTS.items():
        _write(out, name, *make_cert(name, spec, ca_cert, ca_key))
    # A CA nobody trusts, and a client certificate from it: for the "refused" tests. Its key is not kept.
    other_ca, other_key = make_ca(f"{ORGANISATION} untrusted CA")
    untrusted = out / UNTRUSTED_DIR
    untrusted.mkdir(parents=True, exist_ok=True)
    (untrusted / "ca.crt").write_bytes(other_ca.public_bytes(serialization.Encoding.PEM))
    _write(untrusted, UNTRUSTED_CLIENT, *make_cert(UNTRUSTED_CLIENT, CERTS[UNTRUSTED_CLIENT], other_ca, other_key))
    return (f"Certificates made in {out} ({reason}): lab CA, {', '.join(CERTS)}; "
            f"valid for {CERT_DAYS} days")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create the lab's certificates (lab CA, servers, clients)")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT, help="folder for the certificates (default: certs)")
    parser.add_argument("--renew", action="store_true", help="make new certificates even if the current ones are valid")
    args = parser.parse_args(argv)
    print(make_all(args.out, args.renew))
    return 0


if __name__ == "__main__":
    sys.exit(main())
