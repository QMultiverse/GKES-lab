package lab.consumer;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.HashSet;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The consumer's mutation switches: off by default, each changes only what mutation/mutants.json says. */
class MutantsTest {

    private static final Instant NOW = Instant.parse("2026-12-26T09:15:30Z");
    private final EventTransformer transformer = new EventTransformer(new ObjectMapper());

    @AfterEach
    void switchOff() {
        Mutants.set(null);
    }

    private EventTransformer.Document employee(String mutant, String salary) throws Exception {
        Mutants.set(mutant);
        return transformer.transform("employee-events", 0, 7, "k",
                "{\"name\": \"Ann\", \"department\": \"Sales\", \"age\": \"30\", \"salary\": " + salary + "}", NOW);
    }

    @Test
    void onlyKnownConsumerNamesSwitchAMutantOn() {
        assertNull(Mutants.fromEnvironment(null));
        assertNull(Mutants.fromEnvironment("none"));
        assertNull(Mutants.fromEnvironment("g01-search-ignores-department"));
        assertEquals("c02-wrong-index", Mutants.fromEnvironment(" c02-wrong-index "));
    }

    @Test
    void theListMatchesMutantsJson() throws Exception {
        Path list = Path.of("..", "..", "mutation", "mutants.json");
        Assumptions.assumeTrue(Files.exists(list), "mutation/mutants.json is not here (e.g. a Docker build)");
        Set<String> consumer = new HashSet<>();
        for (JsonNode m : new ObjectMapper().readTree(Files.readString(list, StandardCharsets.UTF_8)).get("mutants")) {
            if ("consumer".equals(m.get("component").asText())) {
                consumer.add(m.get("id").asText());
            }
        }
        assertEquals(Mutants.KNOWN, consumer);
    }

    @Test
    void normalDocument() throws Exception {
        EventTransformer.Document d = employee(null, "70000");
        ObjectNode doc = d.source();
        assertEquals("Sales", doc.get("department").asText());
        assertTrue(doc.get("age").isIntegralNumber());
        assertEquals("employee", doc.get("event_type").asText());
        assertEquals("standard", doc.get("salary_category").asText());
        assertEquals("kafka-messages-employee-events-2026.12.26", d.index());
    }

    @Test
    void transformerMutants() throws Exception {
        assertFalse(employee("c01-drop-department", "1").source().has("department"));
        assertEquals("kafka-messages-2026.12.26", employee("c02-wrong-index", "1").index());
        assertEquals("high", employee("c03-salary-boundary", "70000").source().get("salary_category").asText());
        assertFalse(employee("c05-no-event-type", "1").source().has("event_type"));
        assertTrue(employee("c06-age-as-text", "1").source().get("age").isTextual());
    }

    @Test
    void noExpiryCheck() {
        MessageVerifier verifier = new MessageVerifier("s", Duration.ofMinutes(5));
        byte[] value = "{}".getBytes(StandardCharsets.UTF_8);
        String signedAt = String.valueOf(NOW.minus(Duration.ofHours(2)).getEpochSecond());
        RecordHeaders headers = new RecordHeaders();
        headers.add(MessageVerifier.SIGNATURE, verifier.signature("t", signedAt, null, value)
                .getBytes(StandardCharsets.UTF_8));
        headers.add(MessageVerifier.KEY_ID, "k1".getBytes(StandardCharsets.UTF_8));
        headers.add(MessageVerifier.SIGNED_AT, signedAt.getBytes(StandardCharsets.UTF_8));
        assertEquals(MessageVerifier.Problem.EXPIRED, verifier.check("t", null, value, headers, NOW));
        Mutants.set("c04-no-expiry-check");
        assertNull(verifier.check("t", null, value, headers, NOW));
    }
}
