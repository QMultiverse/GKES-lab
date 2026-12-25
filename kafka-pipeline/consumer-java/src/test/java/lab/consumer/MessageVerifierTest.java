package lab.consumer;

import org.apache.kafka.common.header.internals.RecordHeaders;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;

class MessageVerifierTest {

    private static final String TOPIC = "employee-events";
    private static final byte[] KEY = bytes("42");
    private static final byte[] VALUE = bytes("{\"name\": \"Ann\"}");
    private static final long SIGNED_AT = 1_700_000_000L;
    // Made by the Python side (security/clients.py sign_message) with secret "test-secret" at SIGNED_AT:
    // proves both sides sign exactly the same bytes
    private static final String PYTHON_SIGNATURE = "463ba5672e5740bdaaa6f699c30ad23a2a14e9a57a7b9097bd79690b638ca530";
    private static final String PYTHON_SIGNATURE_NO_KEY = "327994a91cc231ab7213b66557aeea7461ac7046b38cd420c63f1453517dcb21";

    private final MessageVerifier verifier = new MessageVerifier("test-secret", Duration.ofMinutes(5));
    private final Instant now = Instant.ofEpochSecond(SIGNED_AT + 60);

    private static byte[] bytes(String s) {
        return s.getBytes(StandardCharsets.UTF_8);
    }

    private static RecordHeaders headers(String signature, String keyId, String signedAt) {
        RecordHeaders headers = new RecordHeaders();
        if (signature != null) {
            headers.add(MessageVerifier.SIGNATURE, bytes(signature));
        }
        if (keyId != null) {
            headers.add(MessageVerifier.KEY_ID, bytes(keyId));
        }
        if (signedAt != null) {
            headers.add(MessageVerifier.SIGNED_AT, bytes(signedAt));
        }
        return headers;
    }

    private static RecordHeaders signed(String signature) {
        return headers(signature, "k1", String.valueOf(SIGNED_AT));
    }

    @Test
    void acceptsTheSignatureThePythonProducersMake() {
        assertNull(verifier.check(TOPIC, KEY, VALUE, signed(PYTHON_SIGNATURE), now));
        assertNull(verifier.check(TOPIC, null, VALUE, signed(PYTHON_SIGNATURE_NO_KEY), now));
    }

    @Test
    void rejectsAChangedValueKeyOrTopic() {
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE,
                verifier.check(TOPIC, KEY, bytes("{\"name\": \"Bob\"}"), signed(PYTHON_SIGNATURE), now));
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE,
                verifier.check(TOPIC, bytes("43"), VALUE, signed(PYTHON_SIGNATURE), now));
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE,
                verifier.check("system-logs", KEY, VALUE, signed(PYTHON_SIGNATURE), now));
    }

    @Test
    void rejectsASignatureMadeWithAnotherSecret() {
        MessageVerifier other = new MessageVerifier("another-secret", Duration.ofMinutes(5));
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE, other.check(TOPIC, KEY, VALUE, signed(PYTHON_SIGNATURE), now));
    }

    @Test
    void rejectsUnsignedMessagesAndUnknownKeys() {
        assertEquals(MessageVerifier.Problem.UNSIGNED, verifier.check(TOPIC, KEY, VALUE, new RecordHeaders(), now));
        assertEquals(MessageVerifier.Problem.UNSIGNED,
                verifier.check(TOPIC, KEY, VALUE, headers(PYTHON_SIGNATURE, "k1", null), now));
        assertEquals(MessageVerifier.Problem.UNKNOWN_KEY,
                verifier.check(TOPIC, KEY, VALUE, headers(PYTHON_SIGNATURE, "k2", String.valueOf(SIGNED_AT)), now));
    }

    @Test
    void rejectsMessagesSignedTooLongAgoOrInTheFuture() {
        assertEquals(MessageVerifier.Problem.EXPIRED, verifier.check(TOPIC, KEY, VALUE, signed(PYTHON_SIGNATURE),
                Instant.ofEpochSecond(SIGNED_AT + 301)));
        assertEquals(MessageVerifier.Problem.EXPIRED, verifier.check(TOPIC, KEY, VALUE, signed(PYTHON_SIGNATURE),
                Instant.ofEpochSecond(SIGNED_AT - 301)));
        assertNull(verifier.check(TOPIC, KEY, VALUE, signed(PYTHON_SIGNATURE), Instant.ofEpochSecond(SIGNED_AT + 300)));
    }

    @Test
    void rejectsATimeThatIsNotANumber() {
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE,
                verifier.check(TOPIC, KEY, VALUE, headers(PYTHON_SIGNATURE, "k1", "yesterday"), now));
    }

    @Test
    void needsASecret() {
        assertThrows(IllegalArgumentException.class, () -> new MessageVerifier(" ", Duration.ofMinutes(5)));
        assertThrows(IllegalArgumentException.class, () -> new MessageVerifier(null, Duration.ofMinutes(5)));
    }
}
