package lab.consumer;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.file.Files;

/** Starts the Kafka to Elasticsearch consumer: waits for Elasticsearch, then consumes until stopped. */
public final class App {

    private static final Logger log = LoggerFactory.getLogger(App.class);

    private App() { }

    public static void main(String[] args) throws Exception {
        Settings settings = Settings.fromEnvironment();
        Files.deleteIfExists(settings.readyFile());

        ObjectMapper json = new ObjectMapper();
        ElasticsearchBulkWriter writer = new ElasticsearchBulkWriter(settings.elasticsearchUrl(), json);
        while (!writer.isReachable()) {
            log.info("Waiting for Elasticsearch at {}", settings.elasticsearchUrl());
            Thread.sleep(2_000);
        }

        KafkaToElasticsearch consumer = new KafkaToElasticsearch(settings, new EventTransformer(json), writer);
        Thread loop = new Thread(consumer, "kafka-to-elasticsearch");
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            log.info("Stopping");
            consumer.stop();
            try {
                loop.join(10_000);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }));
        loop.start();
        loop.join();
    }
}
