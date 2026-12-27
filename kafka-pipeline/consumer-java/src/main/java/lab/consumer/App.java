package lab.consumer;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.nio.file.Files;

/** Starts the Kafka to Elasticsearch consumer: waits for Elasticsearch, puts the index template, then consumes
 * until stopped. */
public final class App {

    private static final Logger log = LoggerFactory.getLogger(App.class);

    private App() { }

    public static void main(String[] args) throws Exception {
        Settings settings = Settings.fromEnvironment();
        Files.deleteIfExists(settings.readyFile());

        ObjectMapper json = new ObjectMapper();
        log.info("Starting with {}", settings);  // Settings.toString hides the password
        if (Faults.bulkDelayMs() > 0) {
            log.warn("Fault switched on (LAB_FAULT): {} ms before each bulk write, for the chaos benchmark only",
                    Faults.bulkDelayMs());
        }
        if (Mutants.active() != null) {
            log.warn("Mutant {} is switched on (LAB_MUTANT): this consumer has a deliberate bug, for a mutation "
                    + "run only", Mutants.active());
        }
        ElasticsearchBulkWriter writer = ElasticsearchBulkWriter.from(settings, json);
        for (int status = writer.probe(); status != 200; status = writer.probe()) {
            if (status == 401 || status == 403) {
                log.error("Elasticsearch at {} refuses user '{}' (HTTP {}): check ELASTICSEARCH_USERNAME and "
                        + "ELASTICSEARCH_PASSWORD", settings.elasticsearchUrl(), settings.elasticsearchUsername(), status);
            } else {
                log.info("Waiting for Elasticsearch at {}{}", settings.elasticsearchUrl(),
                        status == -1 ? "" : " (HTTP " + status + ")");
            }
            Thread.sleep(2_000);
        }
        while (!writer.putIndexTemplate()) {
            log.warn("Elasticsearch did not accept the index template '{}': trying again",
                    ElasticsearchBulkWriter.TEMPLATE_NAME);
            Thread.sleep(2_000);
        }
        log.info("Index template '{}' in place for kafka-messages-*", ElasticsearchBulkWriter.TEMPLATE_NAME);

        // Prometheus metrics first, so the observability stack sees the consumer even while it waits for Kafka
        ConsumerMetrics metrics = new ConsumerMetrics();
        metrics.initialise(settings.topics());
        metrics.serve(settings.metricsPort());
        KafkaToElasticsearch consumer = new KafkaToElasticsearch(settings, new EventTransformer(json), writer,
                metrics);
        Thread loop = new Thread(consumer, "kafka-to-elasticsearch");
        Runtime.getRuntime().addShutdownHook(new Thread(() -> {
            log.info("Stopping");
            consumer.stop();
            try {
                loop.join(10_000);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            metrics.stop();
        }));
        loop.start();
        loop.join();
    }
}
