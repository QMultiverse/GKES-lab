"""
How the Robot libraries connect to the secured services, in one place.

Elasticsearch: HTTPS only, the server's certificate checked against the lab CA, and a username and password.
The tests' user is robot-tests; its password comes from the ES_TESTS_PASSWORD environment variable, which
run.ps1 sets from the lab secrets file (security/lab_secrets.py), never from a Robot variable, so it does not
end up in output.xml, the logs or the evidence uploaded to Xray.
"""

import os
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
CERT_DIR = Path(os.environ.get("LAB_CERT_DIR") or REPO / "certs")
ES_TESTS_USER = "robot-tests"


def es_tests_password():
    password = os.environ.get("ES_TESTS_PASSWORD")
    if not password:
        raise RuntimeError("ES_TESTS_PASSWORD is not set: run the tests through run.ps1, which reads it from the "
                           "lab secrets file (.\\run.ps1 secrets makes that file)")
    return password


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
        ca = Path(ca_cert) if ca_cert else CERT_DIR / "ca.crt"
        if not ca.exists():
            raise FileNotFoundError(f"CA certificate not found: {ca}. Run .\\run.ps1 certs first.")
        options["ca_certs"] = str(ca)
    if credentials:
        options["basic_auth"] = (user, password if password is not None else es_tests_password())
    return options
