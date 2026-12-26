"""
The lab's passwords: one JSON file outside the repository, made once with random values and never printed.

    python -m security.lab_secrets create     (".\\run.ps1 secrets")

The file is %USERPROFILE%\\.lab\\secrets.json, or the file LAB_SECRETS_FILE names (Jenkins: the lab-secrets
credential, a copy of that file). run.ps1 reads it and hands each value to the containers and the Robot tests
as an environment variable, so no password is written into the repository, a Robot log or an Xray upload.

    elastic_password       Elasticsearch's built-in superuser: es-init uses it to create the other users; also
                           the login for Kibana in the browser
    es_consumer_password   user kafka-consumer: the Java consumer writes kafka-messages-*
    es_tests_password      user robot-tests: the Robot tests
    kibana_password        user kibana_system: Kibana's own connection to Elasticsearch
    kafka_hmac_key         the shared secret Kafka messages are signed with (HMAC-SHA256): producers sign, the
                           Java consumer checks
    es_metrics_password    user lab-metrics: the Elasticsearch exporter reads cluster and index statistics
                           (observability; monitor only)
    grafana_admin_password Grafana's admin login (observability/, http://127.0.0.1:3000)

Values already in the file are kept; a value missing from it (one added by a later step) is added.
"""

import argparse
import json
import os
import secrets
import sys
from pathlib import Path

KEYS = ("elastic_password", "es_consumer_password", "es_tests_password", "kibana_password", "kafka_hmac_key",
        "es_metrics_password", "grafana_admin_password")


def read_value(key):
    """One value from the secrets file, or None when the file or the value is missing."""
    path = secrets_file()
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8")).get(key) or None


def secrets_file():
    named = os.environ.get("LAB_SECRETS_FILE")
    return Path(named) if named else Path.home() / ".lab" / "secrets.json"


def new_password():
    # 32 URL-safe characters (letters, digits, - and _): nothing that needs quoting in JSON, a URL or a shell
    return secrets.token_urlsafe(24)


def create(path=None):
    """Makes the file, or adds the values it lacks. Returns a one-line summary without any value."""
    path = Path(path) if path else secrets_file()
    values = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    added = [k for k in KEYS if not values.get(k)]
    if not added:
        return f"Lab secrets in {path}: complete, kept"
    for key in added:
        values[key] = new_password()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values, indent=2) + "\n", encoding="utf-8")
    return f"Lab secrets in {path}: added {', '.join(added)}"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Create the lab's secrets file (random passwords, never printed)")
    parser.add_argument("command", choices=["create"])
    parser.add_argument("--file", type=Path, help="default: LAB_SECRETS_FILE or %%USERPROFILE%%\\.lab\\secrets.json")
    args = parser.parse_args(argv)
    print(create(args.file))
    return 0


if __name__ == "__main__":
    sys.exit(main())
