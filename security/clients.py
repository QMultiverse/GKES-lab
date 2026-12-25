"""
How the lab's Python code connects to the secured services, in one place (the Robot libraries and the gRPC
service's Kafka publisher).

Elasticsearch: HTTPS only, the server's certificate checked against the lab CA, and a username and password.
The tests' user is robot-tests; its password comes from the ES_TESTS_PASSWORD environment variable, which
run.ps1 sets from the lab secrets file (security/lab_secrets.py), never from a Robot variable, so it does not
end up in output.xml, the logs or the evidence uploaded to Xray.

Kafka: TLS with a client certificate (the broker refuses clients without one, and its permissions are per
certificate), and every message signed with HMAC-SHA256 (sign_message): the Java consumer checks the signature
and sends messages that fail to the dead-letter topic instead of Elasticsearch.
"""

import hashlib
import hmac
import os
import time
from pathlib import Path

from security import lab_secrets

REPO = Path(__file__).resolve().parent.parent
CERT_DIR = Path(os.environ.get("LAB_CERT_DIR") or REPO / "certs")
ES_TESTS_USER = "robot-tests"

# Kafka message signing: the header names and the key id the Java consumer expects (MessageVerifier.java)
SIGNATURE_HEADER = "x-signature"
KEY_ID_HEADER = "x-key-id"
SIGNED_AT_HEADER = "x-signed-at"
KEY_ID = "k1"


def es_tests_password():
    password = os.environ.get("ES_TESTS_PASSWORD")
    if not password:
        raise RuntimeError("ES_TESTS_PASSWORD is not set: run the tests through run.ps1, which reads it from the "
                           "lab secrets file (.\\run.ps1 secrets makes that file)")
    return password


def _ca(ca_cert):
    ca = Path(ca_cert) if ca_cert else CERT_DIR / "ca.crt"
    if not ca.exists():
        raise FileNotFoundError(f"CA certificate not found: {ca}. Run .\\run.ps1 certs first.")
    return ca


def elasticsearch_options(host="localhost", port=9200, scheme="https", ca_cert=None, user=ES_TESTS_USER,
                          password=None, credentials=True):
    """
    Keyword arguments for elasticsearch.Elasticsearch(...).

    scheme: https; http only to show the server refuses it
    ca_cert: the CA the server's certificate must be signed by (the lab CA by default)
    user, password: robot-tests and ES_TESTS_PASSWORD by default
    credentials: False to connect without a username and password
    """
    options = {"hosts": [f"{scheme}://{host}:{port}"], "request_timeout": 30}
    if scheme == "https":
        options["ca_certs"] = str(_ca(ca_cert))
    if credentials:
        options["basic_auth"] = (user, password if password is not None else es_tests_password())
    return options


def kafka_options(client="robot-tests", tls=True, ca_cert=None, cert_dir=None):
    """
    Keyword arguments for kafka-python's KafkaProducer, KafkaConsumer and KafkaAdminClient: TLS, checking the
    broker's certificate against the lab CA, with the client's certificate certs/<client>.crt (its identity for
    Kafka's permissions). client None: TLS without a client certificate. tls False: plain text (only to show
    the broker refuses it). cert_dir: where the client certificate is (certs/untrusted for one from another CA).
    """
    if not tls:
        return {"security_protocol": "PLAINTEXT"}
    options = {"security_protocol": "SSL", "ssl_cafile": str(_ca(ca_cert)), "ssl_check_hostname": True}
    if client:
        folder = Path(cert_dir) if cert_dir else CERT_DIR
        cert, key = folder / f"{client}.crt", folder / f"{client}.key"
        if not cert.exists():
            raise FileNotFoundError(f"Client certificate not found: {cert}. Run .\\run.ps1 certs first.")
        options.update(ssl_certfile=str(cert), ssl_keyfile=str(key))
    return options


def hmac_secret():
    """The Kafka signing secret: KAFKA_HMAC_SECRET (run.ps1 sets it), else read from the lab secrets file."""
    secret = os.environ.get("KAFKA_HMAC_SECRET") or lab_secrets.read_value("kafka_hmac_key")
    if not secret:
        raise RuntimeError("No Kafka signing secret: KAFKA_HMAC_SECRET is not set and the lab secrets file has no "
                           "kafka_hmac_key (.\\run.ps1 secrets adds it)")
    return secret


def signed_content(topic, key, value, signed_at):
    """
    The bytes the signature covers: topic, time and key length on one line each, then the key and the value.
    The topic and time stop a valid message being replayed later or on another topic; the key length keeps the
    boundary between key and value unambiguous. MessageVerifier.java builds exactly the same bytes.
    """
    key = key or b""
    return f"{topic}\n{signed_at}\n{len(key)}\n".encode("utf-8") + key + value


def sign_message(topic, key, value, secret=None, signed_at=None, key_id=KEY_ID):
    """
    The Kafka headers that sign a message: [(name, bytes)], for producer.send(..., headers=...).
    key and value are the bytes sent; secret: hmac_secret() by default; signed_at: now (Unix seconds) by default.
    """
    signed_at = str(int(time.time()) if signed_at is None else int(signed_at))
    secret = secret if secret is not None else hmac_secret()
    signature = hmac.new(secret.encode("utf-8"), signed_content(topic, key, value, signed_at),
                         hashlib.sha256).hexdigest()
    return [(SIGNATURE_HEADER, signature.encode("ascii")), (KEY_ID_HEADER, key_id.encode("ascii")),
            (SIGNED_AT_HEADER, signed_at.encode("ascii"))]
