package lab.consumer;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ElasticsearchBulkWriterTest {

    private final ObjectMapper json = new ObjectMapper();
    private final ElasticsearchBulkWriter writer = new ElasticsearchBulkWriter("http://localhost:9200", json);

    @Test
    void bulkBodyHasAnActionLineAndADocumentLinePerDocument() throws Exception {
        var doc = new EventTransformer.Document("kafka-messages-t-2026.12.24", "t-0-5",
                json.createObjectNode().put("name", "Jane"));
        assertEquals("{\"index\":{\"_index\":\"kafka-messages-t-2026.12.24\",\"_id\":\"t-0-5\"}}\n"
                + "{\"name\":\"Jane\"}\n", writer.bulkBody(List.of(doc)));
    }

    @Test
    void busyOrFailingElasticsearchMeansRetry() {
        assertTrue(writer.outcome(429, "").retry());
        assertTrue(writer.outcome(503, "").retry());
        assertTrue(writer.outcome(200, "{\"errors\": true, \"items\": [{\"index\": {\"_id\": \"a\", \"status\": 429}}]}")
                .retry());
    }

    @Test
    void documentsRefusedForGoodAreReportedNotRetried() {
        var outcome = writer.outcome(200, "{\"errors\": true, \"items\": ["
                + "{\"index\": {\"_id\": \"a\", \"status\": 201}},"
                + "{\"index\": {\"_id\": \"b\", \"status\": 400, \"error\": {\"reason\": \"failed to parse field [age]\"}}}]}");
        assertFalse(outcome.retry());
        assertEquals(1, outcome.rejected().size());
        assertEquals("b", outcome.rejected().get(0).id());
        assertEquals("failed to parse field [age]", outcome.rejected().get(0).reason());
    }

    @Test
    void indexTemplateMapsTheDateAndNumberFieldsOfEveryKafkaIndex() throws Exception {
        var template = json.readTree(ElasticsearchBulkWriter.indexTemplate());
        assertEquals("kafka-messages-*", template.path("index_patterns").get(0).asText());
        var fields = template.path("template").path("mappings").path("properties");
        assertEquals("date", fields.path("@timestamp").path("type").asText());
        assertEquals("date", fields.path("processed_at").path("type").asText());
        assertEquals("float", fields.path("salary").path("type").asText());
        assertEquals("long", fields.path("age").path("type").asText());
    }

    @Test
    void successfulBatchHasNothingRejected() {
        var outcome = writer.outcome(200, "{\"errors\": false, \"items\": []}");
        assertFalse(outcome.retry());
        assertTrue(outcome.rejected().isEmpty());
    }
}
