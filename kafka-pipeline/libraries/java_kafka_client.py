"""
Runs the Java Kafka test client (lab.client.KafkaTestClient, in the consumer's jar) for the Robot keywords:
KafkaLibrary.py sends and reads messages through it, so the tests talk to Kafka through Java.

The request goes to the client as JSON on standard input and the answer comes back as JSON on standard output;
the signing secret is passed in the KAFKA_HMAC_SECRET environment variable, never on the command line. The
client connects with TLS as robot-tests (certs/robot-tests.pem: key and certificate in one file, made by
.\\run.ps1 certs), the same identity and permissions the Python clients use.

The jar is built by "mvn package" in kafka-pipeline/consumer-java; run.ps1 builds it before the Kafka suite
when it is missing or older than the Java sources, and Jenkins' "Build: consumer" stage packages it.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from security.clients import CERT_DIR, hmac_secret  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
JAR = Path(os.environ.get('KAFKA_TEST_CLIENT_JAR')
           or REPO / 'kafka-pipeline' / 'consumer-java' / 'target' / 'kafka-es-consumer.jar')
MAIN_CLASS = 'lab.client.KafkaTestClient'
CLIENT = 'robot-tests'
# Quick start for a short-lived JVM: the client runs for seconds, so skip the optimising compiler
JVM_OPTIONS = ['-XX:TieredStopAtLevel=1', '-Xshare:auto']


class JavaKafkaClientError(RuntimeError):
    """The Java client could not do what was asked (its message says why)."""


def _java():
    """java from JAVA_HOME if set, else from the PATH."""
    home = os.environ.get('JAVA_HOME')
    if home:
        for name in ('java.exe', 'java'):
            candidate = Path(home) / 'bin' / name
            if candidate.exists():
                return str(candidate)
    found = shutil.which('java')
    if not found:
        raise JavaKafkaClientError('Java not found: install Java 17 or later, or set JAVA_HOME')
    return found


class JavaKafkaClient:
    """Sends and reads Kafka messages through the Java test client."""

    def __init__(self, bootstrap_servers='localhost:9092', client=CLIENT, cert_dir=None):
        folder = Path(cert_dir) if cert_dir else CERT_DIR
        self.connection = {
            'bootstrap': bootstrap_servers,
            'ca': str(folder / 'ca.crt'),
            'keystore': str(folder / f'{client}.pem'),
        }
        for name in ('ca', 'keystore'):
            if not Path(self.connection[name]).exists():
                raise FileNotFoundError(f"{self.connection[name]} not found. Run .\\run.ps1 certs first.")

    def _run(self, command, request, timeout):
        if not JAR.exists():
            raise JavaKafkaClientError(
                f"The Java Kafka client is not built ({JAR}): run "
                "mvn -f kafka-pipeline\\consumer-java\\pom.xml package (run.ps1 does it before the Kafka suite)")
        env = dict(os.environ, KAFKA_HMAC_SECRET=hmac_secret())
        result = subprocess.run(
            [_java(), *JVM_OPTIONS, '-cp', str(JAR), MAIN_CLASS, command],
            input=json.dumps({**self.connection, **request}).encode('utf-8'),
            capture_output=True, env=env, timeout=timeout)
        if result.returncode != 0:
            problem = result.stderr.decode('utf-8', errors='replace').strip().splitlines()
            raise JavaKafkaClientError(problem[-1] if problem else f"exit code {result.returncode}")
        return json.loads(result.stdout.decode('utf-8'))

    def produce(self, messages):
        """
        Sends the messages, each a dict: topic, value (text: the exact bytes that are signed and sent), key
        (optional) and problem (optional: tampered | unsigned | wrong secret | expired). Returns, per message,
        {'topic', 'partition', 'offset'}.
        """
        answer = self._run('produce', {'messages': messages}, timeout=120)
        return answer['sent']

    def read(self, topic, test_id=None, count=1, timeout_ms=5000):
        """
        Reads the topic from the beginning until count messages are found (with test_id: only the JSON messages
        with that test_id) or timeout_ms has passed. Returns the records found: {'topic', 'partition', 'offset',
        'key', 'value' (text), 'headers' (dict)}.
        """
        request = {'topic': topic, 'test_id': test_id, 'count': int(count), 'timeout_ms': int(timeout_ms)}
        answer = self._run('read', request, timeout=int(timeout_ms) / 1000 + 60)
        return answer['records']
