package lab.consumer;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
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

    // A CA certificate made only for this test (its key was thrown away): public data, safe to keep here
    private static final String TEST_CA = String.join("\n",
            "-----BEGIN CERTIFICATE-----",
            "MIIDOTCCAiGgAwIBAgIUPqYeh1v6MpwQ5xleSh5NRjncnX4wDQYJKoZIhvcNAQEL",
            "BQAwMzERMA8GA1UECgwIR0tFUyBsYWIxHjAcBgNVBAMMFWNvbnN1bWVyIHVuaXQg",
            "dGVzdCBDQTAeFw0yNjEyMjUwNDQxMTFaFw0yODEyMjQwNDQ2MTFaMDMxETAPBgNV",
            "BAoMCEdLRVMgbGFiMR4wHAYDVQQDDBVjb25zdW1lciB1bml0IHRlc3QgQ0EwggEi",
            "MA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIBAQDE4iWCCqHtsVA18nDbOo0rCAk4",
            "iPcVuOQfLDWCL3d4lVh2dNHSZnVxOrOMpaT4ooqOT7o/3TBTk3lZJlJvHWJp+jSP",
            "H2cQobCTISRpwIB6BN0b7/PDrBAlF0QTeMYQASMSC8VMI4gvmpz/bkc0NjedQrfi",
            "2lh/FQJ657+NRO1zyC5HUXWIu8V+Eoe7Ntlrxu90Rvp6n6cP0HTPsiOMMxjezTHk",
            "l7HqHswfVhDy+8ZVGDTXeVrRXcvpFgefiH5BBTImf6NEdLmYXN/JPEqNiTXcdbSv",
            "TckX2NDPZSzisfUXu3afegIIrJIjXkH30zhVJw0jxkBuCvYJ8tNfPJ1s3iaFAgMB",
            "AAGjRTBDMBIGA1UdEwEB/wQIMAYBAf8CAQAwDgYDVR0PAQH/BAQDAgGGMB0GA1Ud",
            "DgQWBBRxu85/UC8heZOj96Jp7bGTa7pzHzANBgkqhkiG9w0BAQsFAAOCAQEAjNqr",
            "i3UcPT5jy1WEuxz9seMiMDesQUmFSVkFpOs5YpaXGG5Di7lAJgjFHdzUT3SHjAVq",
            "pDp5uCECNQqAI5X54yoEYlwMTchliY6foIW6W34Ks+u6sQMTpiURa+ZTdNKVMBm+",
            "8lltUtRHd+xEiIUa8O/QjX7ubTJryL/crHzgi5h3KSQaUvi4N7+x/xJy7vyf/Mxd",
            "rx4kq14FAL5dYQR2H+UrbvcjbkmMpJjNOqLAkOz1steCBWKsmjMG9tBPnOzCTDdY",
            "FOu9IAO2wJfNj6iYaiUIhd0gnVUm55MnBsqz+gqvqN4wb0v6WO3BrPJWy4WF1t6k",
            "62KhiuhJtId1GHYXTA==",
            "-----END CERTIFICATE-----");

    @Test
    void basicAuthorizationIsUserColonPasswordInBase64() {
        // "kafka-consumer:secret" in Base64
        assertEquals("Basic a2Fma2EtY29uc3VtZXI6c2VjcmV0",
                ElasticsearchBulkWriter.basicAuthorization("kafka-consumer", "secret"));
    }

    @Test
    void trustsTheCaInAPemFile() throws Exception {
        Path pem = Files.createTempFile("ca", ".crt");
        try {
            Files.writeString(pem, TEST_CA + "\n");
            assertNotNull(ElasticsearchBulkWriter.trusting(pem));
            // and a writer with credentials and that CA can be built
            assertNotNull(new ElasticsearchBulkWriter("https://elasticsearch:9200", "kafka-consumer", "secret", pem, json));
        } finally {
            Files.deleteIfExists(pem);
        }
    }

    @Test
    void aMissingOrEmptyCaFileIsAClearError() throws Exception {
        Path missing = Path.of("no-such-ca.crt");
        IllegalStateException e = assertThrows(IllegalStateException.class,
                () -> ElasticsearchBulkWriter.trusting(missing));
        assertTrue(e.getMessage().contains("no-such-ca.crt"), e.getMessage());

        Path empty = Files.createTempFile("empty", ".crt");
        try {
            assertThrows(IllegalStateException.class, () -> ElasticsearchBulkWriter.trusting(empty));
        } finally {
            Files.deleteIfExists(empty);
        }
    }
}
