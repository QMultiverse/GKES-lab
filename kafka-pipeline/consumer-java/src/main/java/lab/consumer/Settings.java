package lab.consumer;

import java.nio.file.Path;
import java.util.Arrays;
import java.util.List;
import java.util.Map;

/** The consumer's settings, from environment variables (set in docker-compose.yml), with local defaults. */
public record Settings(
        String bootstrapServers,
        List<String> topics,
        String groupId,
        String elasticsearchUrl,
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
        return new Settings(
                env.getOrDefault("KAFKA_BOOTSTRAP_SERVERS", "localhost:9092"),
                topics,
                env.getOrDefault("KAFKA_GROUP_ID", "kafka-es-consumer"),
                stripTrailingSlash(env.getOrDefault("ELASTICSEARCH_URL", "http://localhost:9200")),
                Path.of(env.getOrDefault("READY_FILE", "/tmp/ready")));
    }

    private static String stripTrailingSlash(String url) {
        return url.endsWith("/") ? url.substring(0, url.length() - 1) : url;
    }
}
