package lab.consumer;

import org.junit.jupiter.api.Test;

import java.nio.file.Path;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

class SettingsTest {

    @Test
    void elasticsearchConnectionComesFromTheEnvironment() {
        Settings settings = Settings.from(Map.of(
                "ELASTICSEARCH_URL", "https://elasticsearch:9200/",
                "ELASTICSEARCH_USERNAME", "kafka-consumer",
                "ELASTICSEARCH_PASSWORD", "s3cret-value",
                "ELASTICSEARCH_CA_CERT", "/certs/ca.crt"));
        assertEquals("https://elasticsearch:9200", settings.elasticsearchUrl());
        assertEquals("kafka-consumer", settings.elasticsearchUsername());
        assertEquals("s3cret-value", settings.elasticsearchPassword());
        assertEquals(Path.of("/certs/ca.crt"), settings.elasticsearchCaCert());
    }

    @Test
    void withoutThemThereAreNoCredentialsAndNoOwnCa() {
        Settings settings = Settings.from(Map.of("ELASTICSEARCH_USERNAME", " "));
        assertEquals("http://localhost:9200", settings.elasticsearchUrl());
        assertNull(settings.elasticsearchUsername());
        assertNull(settings.elasticsearchPassword());
        assertNull(settings.elasticsearchCaCert());
        assertEquals(0, settings.metricsPort(), "metrics off unless METRICS_PORT is set");
    }

    @Test
    void theMetricsPortComesFromTheEnvironment() {
        assertEquals(9404, Settings.from(Map.of("METRICS_PORT", " 9404 ")).metricsPort());
    }

    @Test
    void kafkaSecurityAndSigningComeFromTheEnvironment() {
        Settings settings = Settings.from(Map.of(
                "KAFKA_SECURITY_PROTOCOL", "SSL",
                "KAFKA_SSL_CA_CERT", "/certs/ca.crt",
                "KAFKA_SSL_KEYSTORE", "/certs/kafka-consumer.pem",
                "KAFKA_HMAC_SECRET", "signing-s3cret",
                "MAX_MESSAGE_AGE_SECONDS", "120"));
        assertEquals("SSL", settings.kafkaSecurityProtocol());
        assertEquals(Path.of("/certs/ca.crt"), settings.kafkaSslCaCert());
        assertEquals(Path.of("/certs/kafka-consumer.pem"), settings.kafkaSslKeystore());
        assertEquals("signing-s3cret", settings.hmacSecret());
        assertEquals(java.time.Duration.ofSeconds(120), settings.maxMessageAge());
        assertEquals("pipeline-dead-letter", settings.deadLetterTopic());
        String shown = settings.toString();
        assertFalse(shown.contains("signing-s3cret"), shown);
        assertTrue(shown.contains("hmacSecret=***"), shown);
    }

    @Test
    void toStringNeverShowsThePassword() {
        String shown = Settings.from(Map.of("ELASTICSEARCH_USERNAME", "kafka-consumer",
                "ELASTICSEARCH_PASSWORD", "s3cret-value")).toString();
        assertFalse(shown.contains("s3cret-value"), shown);
        assertTrue(shown.contains("elasticsearchPassword=***"), shown);
        assertTrue(shown.contains("kafka-consumer"), shown);
    }
}
