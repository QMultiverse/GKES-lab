package lab.client;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import lab.consumer.MessageVerifier;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Every message the test client builds is checked with the consumer's own MessageVerifier: a correctly signed one
 * passes, and each deliberate problem fails for the reason the dead-letter tests expect.
 */
class TestMessagesTest {

    private static final String SECRET = "lab-secret-for-tests";
    private static final String TOPIC = "employee-events";
    private static final String VALUE = "{\"name\": \"Mallory\", \"test_id\": \"tc022-abc\"}";
    private static final Instant NOW = Instant.parse("2026-12-26T10:00:00Z");

    private final TestMessages messages = new TestMessages(SECRET);
    private final MessageVerifier consumerCheck = new MessageVerifier(SECRET, Duration.ofMinutes(5));

    private MessageVerifier.Problem check(ProducerRecord<byte[], byte[]> record) {
        return consumerCheck.check(record.topic(), record.key(), record.value(), record.headers(), NOW);
    }

    @Test
    void correctlySignedMessagePassesTheConsumersCheck() {
        ProducerRecord<byte[], byte[]> record = messages.record(TOPIC, null, VALUE, TestMessages.Problem.NONE, NOW);
        assertNull(check(record));
        assertEquals(VALUE, new String(record.value(), StandardCharsets.UTF_8));
    }

    @Test
    void signedMessageWithKeyPassesTheConsumersCheck() {
        assertNull(check(messages.record(TOPIC, "employee-7", VALUE, TestMessages.Problem.NONE, NOW)));
    }

    @Test
    void tamperedMessageFailsWithBadSignatureAndStaysValidJson() throws Exception {
        ProducerRecord<byte[], byte[]> record = messages.record(TOPIC, null, VALUE, TestMessages.Problem.TAMPERED, NOW);
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE, check(record));
        JsonNode value = new ObjectMapper().readTree(record.value());
        assertEquals("tc022-abc", value.get("test_id").asText());
        assertTrue(value.get("tampered").asBoolean());
    }

    @Test
    void unsignedMessageHasNoSignatureHeaders() {
        ProducerRecord<byte[], byte[]> record = messages.record(TOPIC, null, VALUE, TestMessages.Problem.UNSIGNED, NOW);
        assertEquals(MessageVerifier.Problem.UNSIGNED, check(record));
        assertFalse(record.headers().iterator().hasNext());
    }

    @Test
    void messageSignedWithAnotherSecretFailsWithBadSignature() {
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE,
                check(messages.record(TOPIC, null, VALUE, TestMessages.Problem.WRONG_SECRET, NOW)));
    }

    @Test
    void messageSignedTenMinutesAgoIsExpired() {
        ProducerRecord<byte[], byte[]> record = messages.record(TOPIC, null, VALUE, TestMessages.Problem.EXPIRED, NOW);
        assertEquals(MessageVerifier.Problem.EXPIRED, check(record));
        String signedAt = new String(record.headers().lastHeader("x-signed-at").value(), StandardCharsets.US_ASCII);
        assertEquals(NOW.minus(Duration.ofMinutes(10)).getEpochSecond(), Long.parseLong(signedAt));
    }

    @Test
    void signatureForOneTopicFailsOnAnother() {
        ProducerRecord<byte[], byte[]> record = messages.record(TOPIC, null, VALUE, TestMessages.Problem.NONE, NOW);
        assertEquals(MessageVerifier.Problem.BAD_SIGNATURE,
                consumerCheck.check("system-logs", record.key(), record.value(), record.headers(), NOW));
    }

    @Test
    void problemsAreParsedFromTheKeywordsWords() {
        assertEquals(TestMessages.Problem.NONE, TestMessages.Problem.parse(null));
        assertEquals(TestMessages.Problem.NONE, TestMessages.Problem.parse(" "));
        assertEquals(TestMessages.Problem.TAMPERED, TestMessages.Problem.parse("tampered"));
        assertEquals(TestMessages.Problem.UNSIGNED, TestMessages.Problem.parse("Unsigned"));
        assertEquals(TestMessages.Problem.WRONG_SECRET, TestMessages.Problem.parse("wrong secret"));
        assertEquals(TestMessages.Problem.EXPIRED, TestMessages.Problem.parse(" expired "));
        assertThrows(IllegalArgumentException.class, () -> TestMessages.Problem.parse("corrupted"));
    }

    @Test
    void tamperingKeepsJsonObjectsValid() {
        assertEquals("{\"tampered\": true}", TestMessages.tamper("{}"));
        assertEquals("{\"a\": 1, \"tampered\": true}", TestMessages.tamper("{\"a\": 1}"));
        assertEquals("plain text!", TestMessages.tamper("plain text"));
    }
}
