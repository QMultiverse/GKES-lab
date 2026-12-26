package lab.client;

import lab.consumer.MessageVerifier;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.common.header.internals.RecordHeaders;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.Locale;

/**
 * Builds the Kafka records the test client sends: signed as the Java consumer requires, or with a deliberate
 * signature problem for the negative tests (the consumer must send those to the dead-letter topic).
 * The signature comes from the consumer's own MessageVerifier, so the tests sign exactly as the consumer checks.
 * No I/O here, so it is fully unit tested.
 */
public final class TestMessages {

    /** A secret that is not the lab's, for the "wrong secret" problem. */
    static final String OTHER_SECRET = "not-the-lab-secret";
    /** How old an "expired" message's signature is: older than the consumer's 5 minutes. */
    static final Duration EXPIRED_AGE = Duration.ofMinutes(10);

    /** What is wrong with a message on purpose; NONE for a correctly signed one. */
    public enum Problem {
        NONE, TAMPERED, UNSIGNED, WRONG_SECRET, EXPIRED;

        /** From the Robot keyword's words: tampered | unsigned | wrong secret | expired (blank: none). */
        public static Problem parse(String text) {
            if (text == null || text.isBlank()) {
                return NONE;
            }
            return switch (text.trim().toLowerCase(Locale.ROOT)) {
                case "tampered" -> TAMPERED;
                case "unsigned" -> UNSIGNED;
                case "wrong secret" -> WRONG_SECRET;
                case "expired" -> EXPIRED;
                default -> throw new IllegalArgumentException(
                        "Unknown problem '" + text + "': use tampered, unsigned, wrong secret or expired");
            };
        }
    }

    private final MessageVerifier labSigner;
    private final MessageVerifier otherSigner;

    public TestMessages(String labSecret) {
        // The maximum age is only used for checking, not for signing
        this.labSigner = new MessageVerifier(labSecret, Duration.ofMinutes(5));
        this.otherSigner = new MessageVerifier(OTHER_SECRET, Duration.ofMinutes(5));
    }

    /** The record to send: value and key as UTF-8 bytes, with the signature headers the problem calls for. */
    public ProducerRecord<byte[], byte[]> record(String topic, String key, String value, Problem problem,
                                                 Instant now) {
        byte[] keyBytes = key == null ? null : key.getBytes(StandardCharsets.UTF_8);
        byte[] valueBytes = value == null ? new byte[0] : value.getBytes(StandardCharsets.UTF_8);
        RecordHeaders headers = new RecordHeaders();
        switch (problem) {
            case NONE -> sign(headers, labSigner, topic, now, keyBytes, valueBytes);
            case TAMPERED -> {
                // Signed, then changed on the way: the signature no longer matches the value
                sign(headers, labSigner, topic, now, keyBytes, valueBytes);
                valueBytes = tamper(value).getBytes(StandardCharsets.UTF_8);
            }
            case UNSIGNED -> { /* no signature headers at all */ }
            case WRONG_SECRET -> sign(headers, otherSigner, topic, now, keyBytes, valueBytes);
            // A real signature, but made 10 minutes ago: a replayed message
            case EXPIRED -> sign(headers, labSigner, topic, now.minus(EXPIRED_AGE), keyBytes, valueBytes);
        }
        return new ProducerRecord<>(topic, null, keyBytes, valueBytes, headers);
    }

    private static void sign(RecordHeaders headers, MessageVerifier signer, String topic, Instant signedAt,
                             byte[] key, byte[] value) {
        String seconds = String.valueOf(signedAt.getEpochSecond());
        headers.add("x-signature", signer.signature(topic, seconds, key, value).getBytes(StandardCharsets.US_ASCII));
        headers.add("x-key-id", "k1".getBytes(StandardCharsets.US_ASCII));
        headers.add("x-signed-at", seconds.getBytes(StandardCharsets.US_ASCII));
    }

    /** The value changed after signing; a JSON object stays a valid JSON object (with "tampered": true). */
    static String tamper(String value) {
        if (value == null) {
            return "!";
        }
        int end = value.lastIndexOf('}');
        if (value.strip().endsWith("}") && end > 0) {
            String before = value.substring(0, end).stripTrailing();
            String separator = before.endsWith("{") ? "" : ", ";
            return before + separator + "\"tampered\": true}";
        }
        return value + "!";
    }
}
