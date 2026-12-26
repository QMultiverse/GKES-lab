package lab.client;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import org.apache.kafka.clients.CommonClientConfigs;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.common.config.SslConfigs;
import org.junit.jupiter.api.Test;

import java.nio.charset.StandardCharsets;
import java.util.Properties;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/** The test client's request handling and Kafka settings (no Kafka needed). */
class KafkaTestClientTest {

    private static final ObjectMapper JSON = new ObjectMapper();

    private static JsonNode json(String text) throws Exception {
        return JSON.readTree(text);
    }

    private static final String CONNECTION =
            "\"bootstrap\": \"localhost:9092\", \"ca\": \"certs/ca.crt\", \"keystore\": \"certs/robot-tests.pem\"";

    @Test
    void connectsWithTlsAndTheClientsCertificate() throws Exception {
        Properties props = KafkaTestClient.connection(json("{" + CONNECTION + "}"));
        assertEquals("localhost:9092", props.get(CommonClientConfigs.BOOTSTRAP_SERVERS_CONFIG));
        assertEquals("SSL", props.get(CommonClientConfigs.SECURITY_PROTOCOL_CONFIG));
        assertEquals("PEM", props.get(SslConfigs.SSL_TRUSTSTORE_TYPE_CONFIG));
        assertEquals("certs/ca.crt", props.get(SslConfigs.SSL_TRUSTSTORE_LOCATION_CONFIG));
        assertEquals("PEM", props.get(SslConfigs.SSL_KEYSTORE_TYPE_CONFIG));
        assertEquals("certs/robot-tests.pem", props.get(SslConfigs.SSL_KEYSTORE_LOCATION_CONFIG));
        assertEquals("https", props.get(SslConfigs.SSL_ENDPOINT_IDENTIFICATION_ALGORITHM_CONFIG));
    }

    @Test
    void aRequestWithoutTheConnectionIsRefused() throws Exception {
        assertThrows(IllegalArgumentException.class,
                () -> KafkaTestClient.connection(json("{\"ca\": \"x\", \"keystore\": \"y\"}")));
        assertThrows(IllegalArgumentException.class,
                () -> KafkaTestClient.connection(json("{\"bootstrap\": \"localhost:9092\", \"keystore\": \"y\"}")));
        assertThrows(IllegalArgumentException.class,
                () -> KafkaTestClient.connection(json("{\"bootstrap\": \"localhost:9092\", \"ca\": \"x\"}")));
    }

    @Test
    void producerWaitsForAllReplicasAndFailsFast() throws Exception {
        Properties props = KafkaTestClient.producerProperties(json("{" + CONNECTION + "}"));
        assertEquals("all", props.get(ProducerConfig.ACKS_CONFIG));
        assertEquals("15000", props.get(ProducerConfig.MAX_BLOCK_MS_CONFIG));
    }

    @Test
    void readerUsesNoConsumerGroupAndCommitsNothing() throws Exception {
        Properties props = KafkaTestClient.consumerProperties(json("{" + CONNECTION + "}"));
        assertFalse(props.containsKey(ConsumerConfig.GROUP_ID_CONFIG));
        assertEquals("false", props.get(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG));
    }

    @Test
    void produceNeedsTheSigningSecretAndMessages() throws Exception {
        JsonNode request = json("{" + CONNECTION + ", \"messages\": [{\"topic\": \"t\", \"value\": \"{}\"}]}");
        assertThrows(IllegalArgumentException.class, () -> KafkaTestClient.produce(request, null));
        assertThrows(IllegalArgumentException.class, () -> KafkaTestClient.produce(request, " "));
        assertThrows(IllegalArgumentException.class,
                () -> KafkaTestClient.produce(json("{" + CONNECTION + ", \"messages\": []}"), "secret"));
        assertThrows(IllegalArgumentException.class,
                () -> KafkaTestClient.produce(json("{" + CONNECTION + "}"), "secret"));
    }

    @Test
    void produceRefusesAnUnknownProblemBeforeConnecting() throws Exception {
        JsonNode request = json("{" + CONNECTION
                + ", \"messages\": [{\"topic\": \"t\", \"value\": \"{}\", \"problem\": \"corrupted\"}]}");
        assertThrows(IllegalArgumentException.class, () -> KafkaTestClient.produce(request, "secret"));
    }

    @Test
    void readMatchesOnlyTheTestsOwnMessages() {
        byte[] own = "{\"test_id\": \"tc022-abc\", \"name\": \"x\"}".getBytes(StandardCharsets.UTF_8);
        byte[] other = "{\"test_id\": \"tc023-def\"}".getBytes(StandardCharsets.UTF_8);
        byte[] notJson = "not json".getBytes(StandardCharsets.UTF_8);
        byte[] array = "[1, 2]".getBytes(StandardCharsets.UTF_8);
        assertTrue(KafkaTestClient.matches(own, "tc022-abc"));
        assertFalse(KafkaTestClient.matches(other, "tc022-abc"));
        assertFalse(KafkaTestClient.matches(notJson, "tc022-abc"));
        assertFalse(KafkaTestClient.matches(array, "tc022-abc"));
        assertFalse(KafkaTestClient.matches(null, "tc022-abc"));
        assertTrue(KafkaTestClient.matches(notJson, null));
    }
}
