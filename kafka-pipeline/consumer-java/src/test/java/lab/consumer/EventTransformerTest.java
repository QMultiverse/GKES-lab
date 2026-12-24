package lab.consumer;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;

import java.time.Instant;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

class EventTransformerTest {

    private static final Instant NOW = Instant.parse("2026-12-24T09:15:30.123456Z");
    private final EventTransformer transformer = new EventTransformer(new ObjectMapper());

    private EventTransformer.Document employee(String salary) throws Exception {
        return transformer.transform("employee-events", 2, 41, "k1",
                "{\"name\": \"Jane Smith\", \"age\": \"30\", \"salary\": " + salary + "}", NOW);
    }

    @Test
    void salaryAboveSeventyThousandIsHigh() throws Exception {
        assertEquals("high", employee("\"70001\"").source().get("salary_category").asText());
    }

    @Test
    void salaryOfExactlySeventyThousandIsStandard() throws Exception {
        assertEquals("standard", employee("70000").source().get("salary_category").asText());
    }

    @Test
    void numbersSentAsTextBecomeNumbers() throws Exception {
        ObjectNode doc = employee("\"85000\"").source();
        assertTrue(doc.get("salary").isDouble());
        assertEquals(85000.0, doc.get("salary").asDouble());
        assertTrue(doc.get("age").isIntegralNumber());
        assertEquals(30, doc.get("age").asInt());
    }

    @Test
    void pipelineFieldsAndKafkaMetadataAreAdded() throws Exception {
        EventTransformer.Document doc = employee("50000");
        ObjectNode source = doc.source();
        assertEquals("kafka-to-elasticsearch", source.get("pipeline").asText());
        assertEquals("employee", source.get("event_type").asText());
        assertEquals("2026-12-24T09:15:30.123Z", source.get("@timestamp").asText());
        assertEquals("2026-12-24T09:15:30.123Z", source.get("processed_at").asText());
        assertEquals("2", source.get("kafka_partition").asText());
        assertEquals("41", source.get("kafka_offset").asText());
        assertEquals("k1", source.get("kafka_key").asText());
    }

    @Test
    void indexIsPerTopicAndDayAndIdIsPerMessage() throws Exception {
        EventTransformer.Document doc = employee("50000");
        assertEquals("kafka-messages-employee-events-2026.12.24", doc.index());
        assertEquals("employee-events-2-41", doc.id());
    }

    @Test
    void eventTypeDependsOnTheTopic() throws Exception {
        assertEquals("system_log", transformer.transform("system-logs", 0, 1, null,
                "{\"level\": \"ERROR\"}", NOW).source().get("event_type").asText());
        assertEquals("user_action", transformer.transform("user-actions", 0, 1, null,
                "{\"user\": \"john\"}", NOW).source().get("event_type").asText());
    }

    @Test
    void grpcEventsKeepTheirOwnEventTypeAndGetASalaryCategory() throws Exception {
        ObjectNode doc = transformer.transform("grpc-employee-events", 0, 7, "12",
                "{\"event_type\": \"employee_created\", \"salary\": 82000}", NOW).source();
        assertEquals("employee_created", doc.get("event_type").asText());
        assertEquals("high", doc.get("salary_category").asText());
    }

    @Test
    void otherTopicsGetNoSalaryCategoryAndNoKeyWhenThereIsNone() throws Exception {
        ObjectNode doc = transformer.transform("user-actions", 0, 1, null,
                "{\"salary\": 90000}", NOW).source();
        assertFalse(doc.has("salary_category"));
        assertFalse(doc.has("kafka_key"));
    }

    @Test
    void messagesThatAreNotJsonObjectsAreRefused() {
        assertThrows(EventTransformer.InvalidMessageException.class,
                () -> transformer.transform("employee-events", 0, 1, null, "not json", NOW));
        assertThrows(EventTransformer.InvalidMessageException.class,
                () -> transformer.transform("employee-events", 0, 1, null, "[1, 2]", NOW));
        assertThrows(EventTransformer.InvalidMessageException.class,
                () -> transformer.transform("employee-events", 0, 1, null, null, NOW));
    }
}
