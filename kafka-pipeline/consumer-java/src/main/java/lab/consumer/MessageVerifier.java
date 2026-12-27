package lab.consumer;

import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.header.Headers;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.io.ByteArrayOutputStream;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.HexFormat;

/**
 * Checks a Kafka message's HMAC-SHA256 signature, made by the producer with the shared secret (the lab secrets
 * file's kafka_hmac_key). The producer sends three headers:
 *
 *   x-signature   the signature, hex
 *   x-key-id      which secret signed it (k1: the only one)
 *   x-signed-at   when, in Unix seconds
 *
 * The signature covers topic, time and key length on one line each, then the key and the value (as
 * security/clients.py signed_content builds them), so a message cannot be changed, moved to another topic or
 * replayed later than the maximum age without the check failing. The comparison takes the same time whatever
 * the bytes (MessageDigest.isEqual), so it gives nothing away about the right signature.
 */
public final class MessageVerifier {

    static final String SIGNATURE = "x-signature";
    static final String KEY_ID = "x-key-id";
    static final String SIGNED_AT = "x-signed-at";
    static final String EXPECTED_KEY_ID = "k1";

    /** Why a message failed: also the x-dlq-reason header of its copy in the dead-letter topic. */
    public enum Problem {
        UNSIGNED("unsigned"), UNKNOWN_KEY("unknown-key"), EXPIRED("expired"), BAD_SIGNATURE("bad-signature");

        private final String reason;

        Problem(String reason) {
            this.reason = reason;
        }

        public String reason() {
            return reason;
        }
    }

    private final SecretKeySpec key;
    private final Duration maxAge;

    public MessageVerifier(String secret, Duration maxAge) {
        if (secret == null || secret.isBlank()) {
            throw new IllegalArgumentException("No signing secret: set KAFKA_HMAC_SECRET");
        }
        this.key = new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256");
        this.maxAge = maxAge;
    }

    /** Null when the message is signed correctly and recently; otherwise what is wrong. */
    public Problem check(String topic, byte[] messageKey, byte[] value, Headers headers, Instant now) {
        String signature = header(headers, SIGNATURE);
        String keyId = header(headers, KEY_ID);
        String signedAt = header(headers, SIGNED_AT);
        if (signature == null || keyId == null || signedAt == null) {
            return Problem.UNSIGNED;
        }
        if (!EXPECTED_KEY_ID.equals(keyId)) {
            return Problem.UNKNOWN_KEY;
        }
        long seconds;
        try {
            seconds = Long.parseLong(signedAt);
        } catch (NumberFormatException e) {
            return Problem.BAD_SIGNATURE;
        }
        // Too old (a replay), or too far in the future (a clock that is wrong, or a forged time)
        if (!Mutants.on("c04-no-expiry-check")
                && Duration.between(Instant.ofEpochSecond(seconds), now).abs().compareTo(maxAge) > 0) {
            return Problem.EXPIRED;
        }
        byte[] expected = HexFormat.of().formatHex(sign(topic, signedAt, messageKey, value))
                .getBytes(StandardCharsets.US_ASCII);
        return MessageDigest.isEqual(expected, signature.getBytes(StandardCharsets.US_ASCII))
                ? null : Problem.BAD_SIGNATURE;
    }

    /**
     * The signature (hex) a producer puts in x-signature: used by the test client (lab.client) to sign the
     * messages it injects with exactly the code that checks them.
     */
    public String signature(String topic, String signedAt, byte[] messageKey, byte[] value) {
        return HexFormat.of().formatHex(sign(topic, signedAt, messageKey, value));
    }

    byte[] sign(String topic, String signedAt, byte[] messageKey, byte[] value) {
        byte[] k = messageKey == null ? new byte[0] : messageKey;
        ByteArrayOutputStream content = new ByteArrayOutputStream();
        content.writeBytes((topic + "\n" + signedAt + "\n" + k.length + "\n").getBytes(StandardCharsets.UTF_8));
        content.writeBytes(k);
        content.writeBytes(value == null ? new byte[0] : value);
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(key);
            return mac.doFinal(content.toByteArray());
        } catch (GeneralSecurityException e) {
            throw new IllegalStateException("HmacSHA256 not available", e);
        }
    }

    private static String header(Headers headers, String name) {
        Header header = headers == null ? null : headers.lastHeader(name);
        return header == null || header.value() == null ? null : new String(header.value(), StandardCharsets.UTF_8);
    }
}
