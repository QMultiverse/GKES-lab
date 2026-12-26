package lab.consumer;

import java.nio.file.Path;
import java.time.Duration;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/**
 * The consumer's settings, from environment variables (set in docker-compose.yml), with local defaults.
 *
 * Elasticsearch: ELASTICSEARCH_URL (https://...), ELASTICSEARCH_CA_CERT (the CA its certificate must be signed by),
 * ELASTICSEARCH_USERNAME and ELASTICSEARCH_PASSWORD. Without a username, requests carry no credentials; without a
 * CA certificate, Java's own trusted CAs are used.
 *
 * Kafka: KAFKA_SECURITY_PROTOCOL (SSL), KAFKA_SSL_CA_CERT (the CA the broker's certificate must be signed by) and
 * KAFKA_SSL_KEYSTORE (this consumer's private key and certificate in one PEM file: its identity for Kafka's
 * permissions). Messages: KAFKA_HMAC_SECRET (the signing secret), MAX_MESSAGE_AGE_SECONDS (default 300) and
 * DEAD_LETTER_TOPIC (where messages that fail the check go).
 *
 * Observability: METRICS_PORT, where Prometheus metrics are served (0, the default outside Docker, turns them off).
 */
public record Settings(
        String bootstrapServers,
        List<String> topics,
        String groupId,
        String elasticsearchUrl,
        String elasticsearchUsername,
        String elasticsearchPassword,
        Path elasticsearchCaCert,
        Path readyFile,
        String kafkaSecurityProtocol,
        Path kafkaSslCaCert,
        Path kafkaSslKeystore,
        String hmacSecret,
        Duration maxMessageAge,
        String deadLetterTopic,
        int metricsPort) {

    static final String DEFAULT_TOPICS = "employee-events,system-logs,user-actions,grpc-employee-events";

    public static Settings fromEnvironment() {
        return from(System.getenv());
    }

    static Settings from(Map<String, String> env) {
        List<String> topics = Arrays.stream(env.getOrDefault("KAFKA_TOPICS", DEFAULT_TOPICS).split(","))
                .map(String::trim)
                .filter(t -> !t.isEmpty())
                .toList();
        String caCert = blankToNull(env.get("ELASTICSEARCH_CA_CERT"));
        String kafkaCa = blankToNull(env.get("KAFKA_SSL_CA_CERT"));
        String keystore = blankToNull(env.get("KAFKA_SSL_KEYSTORE"));
return new Settings(
                env.getOrDefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
                topics,
                env.getOrDefault("KAFKA_GROUP_ID", "kafka-es-consumer"),
                stripTrailingSlash(env.getOrDefault("ELASTICSEARCH_URL", "http://localhost:9200")),
                blankToNull(env.get("ELASTICSEARCH_USERNAME")),
                blankToNull(env.get("ELASTICSEARCH_PASSWORD")),
                caCert == null ? null : Path.of(caCert),
                Path.of(env.getOrDefault("READY_FILE", "/tmp/ready")),
                env.getOrDefault("KAFKA_SECURITY_PROTOCOL", "PLAINTEXT"),
                kafkaCa == null ? null : Path.of(kafkaCa),
                keystore == null ? null : Path.of(keystore),
                blankToNull(env.get("KAFKA_HMAC_SECRET")),
                Duration.ofSeconds(Long.parseLong(env.getOrDefault("MAX_MESSAGE_AGE_SECONDS", "300"))),
                env.getOrDefault("DEAD_LETTER_TOPIC", "pipeline-dead-letter"),
                Integer.parseInt(env.getOrDefault("METRICS_PORT", "0").trim()));
    }

    /** Never shows the password or the signing secret, so the settings can be logged safely. */
    @Override
    public String toString() {
        return "Settings[bootstrapServers=" + bootstrapServers + ", topics=" + topics + ", groupId=" + groupId
                + ", elasticsearchUrl=" + elasticsearchUrl + ", elasticsearchUsername=" + elasticsearchUsername
                + ", elasticsearchPassword=" + (elasticsearchPassword == null ? "none" : "***")
                + ", elasticsearchCaCert=" + elasticsearchCaCert + ", readyFile=" + readyFile
                + ", kafkaSecurityProtocol=" + kafkaSecurityProtocol + ", kafkaSslCaCert=" + kafkaSslCaCert
                + ", kafkaSslKeystore=" + kafkaSslKeystore + ", hmacSecret=" + (hmacSecret == null ? "none" : "***")
                + ", maxMessageAge=" + maxMessageAge + ", deadLetterTopic=" + deadLetterTopic
                + ", metricsPort=" + metricsPort + "]";
    }

    private static String blankToNull(String value) {
        return value == null || value.isBlank() ? null : value;
    }

    private static String stripTrailingSlash(String url) {
        return url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
    }
}
