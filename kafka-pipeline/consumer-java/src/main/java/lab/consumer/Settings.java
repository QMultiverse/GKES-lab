package lab.consumer;

import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/**
 * The consumer's settings, from environment variables (set in docker-compose.yml), with local defaults.
 *
 * Elasticsearch: ELASTICSEARCH_URL (https://...), ELASTICSEARCH_CA_CERT (the CA its certificate must be signed by),
 * ELASTICSEARCH_USERNAME and ELASTICSEARCH_PASSWORD. Without a username, requests carry no credentials; without a
 * CA certificate, Java's own trusted CAs are used.
 */
public record Settings(
        String bootstrapServers,
        List<String> topics,
        String groupId,
        String elasticsearchUrl,
        String elasticsearchUsername,
        String elasticsearchPassword,
        Path elasticsearchCaCert,
        Path readyFile) {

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
        return new Settings(
                env.getOrDefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
                topics,
                env.getOrDefault("KAFKA_GROUP_ID", "kafka-es-consumer"),
                stripTrailingSlash(env.getOrDefault("ELASTICSEARCH_URL", "http://localhost:9200")),
                blankToNull(env.get("ELASTICSEARCH_USERNAME")),
                blankToNull(env.get("ELASTICSEARCH_PASSWORD")),
                caCert == null ? null : Path.of(caCert),
                Path.of(env.getOrDefault("READY_FILE", "/tmp/ready")));
    }

    /** Never shows the password, so the settings can be logged safely. */
    @Override
    public String toString() {
        return "Settings[bootstrapServers=" + bootstrapServers + ", topics=" + topics + ", groupId=" + groupId
                + ", elasticsearchUrl=" + elasticsearchUrl + ", elasticsearchUsername=" + elasticsearchUsername
                + ", elasticsearchPassword=" + (elasticsearchPassword == null ? "none" : "***")
                + ", elasticsearchCaCert=" + elasticsearchCaCert + ", readyFile=" + readyFile + "]";
    }

    private static String blankToNull(String value) {
        return value == null || value.isBlank() ? null : value;
    }

    private static String stripTrailingSlash(String url) {
        return url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
    }
}
