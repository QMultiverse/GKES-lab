package lab.consumer;

import com.sun.net.httpserver.HttpServer;
import io.micrometer.core.instrument.Counter;
import io.micrometer.core.instrument.Timer;
import io.micrometer.core.instrument.binder.jvm.ClassLoaderMetrics;
import io.micrometer.core.instrument.binder.jvm.JvmGcMetrics;
import io.micrometer.core.instrument.binder.jvm.JvmMemoryMetrics;
import io.micrometer.core.instrument.binder.jvm.JvmThreadMetrics;
import io.micrometer.core.instrument.binder.kafka.KafkaClientMetrics;
import io.micrometer.core.instrument.binder.system.ProcessorMetrics;
import io.micrometer.core.instrument.binder.system.UptimeMetrics;
import io.micrometer.prometheusmetrics.PrometheusConfig;
import io.micrometer.prometheusmetrics.PrometheusMeterRegistry;
import org.apache.kafka.clients.consumer.Consumer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.Executors;

/**
 * The consumer's Prometheus metrics (observability, docs/design/stage-2-observability.md), served on
 * http://lab-kafka-consumer:9404/metrics inside Docker only (METRICS_PORT; 0 turns the endpoint off):
 *
 *   lab_consumer_records_total{topic}            messages read from Kafka (a retried batch counts again)
 *   lab_consumer_indexed_total                   documents Elasticsearch accepted
 *   lab_consumer_index_rejected_total            documents Elasticsearch refused (mapping errors and the like)
 *   lab_consumer_dead_letters_total{reason}      messages sent to the dead-letter topic: unsigned, unknown-key,
 *                                                expired, bad-signature
 *   lab_consumer_skipped_total                   signed but not usable (not JSON): logged and left out
 *   lab_consumer_batch_retries_total             batches that will be retried (Elasticsearch or the
 *                                                dead-letter topic unavailable)
 *   lab_consumer_bulk_seconds                    how long each bulk write to Elasticsearch took (histogram)
 *   lab_consumer_end_to_end_seconds{topic}       from the message's Kafka timestamp until it was indexed
 *   kafka_consumer_*                             the Kafka client's own metrics (lag, fetch rate, ...)
 *   jvm_*, process_*, system_*                   the JVM: memory, garbage collection, threads, CPU, uptime
 *
 * No message content is ever a label. Metrics never stop the consumer: if the port is taken, it runs without them.
 */
public final class ConsumerMetrics {

    private static final Logger log = LoggerFactory.getLogger(ConsumerMetrics.class);
    static final String CONTENT_TYPE = "text/plain; version=0.0.4; charset=utf-8";

    private final PrometheusMeterRegistry registry = new PrometheusMeterRegistry(PrometheusConfig.DEFAULT);
    private final Counter indexed;
    private final Counter indexRejected;
    private final Counter skipped;
    private final Counter batchRetries;
    private final Timer bulk;
    private HttpServer server;

    public ConsumerMetrics() {
        indexed = Counter.builder("lab.consumer.indexed").description("Documents Elasticsearch accepted")
                .register(registry);
        indexRejected = Counter.builder("lab.consumer.index.rejected")
                .description("Documents Elasticsearch refused").register(registry);
        skipped = Counter.builder("lab.consumer.skipped").description("Signed messages that are not usable JSON")
                .register(registry);
        batchRetries = Counter.builder("lab.consumer.batch.retries")
                .description("Batches retried because Elasticsearch or the dead-letter topic was unavailable")
                .register(registry);
        bulk = Timer.builder("lab.consumer.bulk").description("Bulk writes to Elasticsearch")
                .publishPercentileHistogram().minimumExpectedValue(Duration.ofMillis(1))
                .maximumExpectedValue(Duration.ofSeconds(30)).register(registry);
        new JvmMemoryMetrics().bindTo(registry);
        new JvmGcMetrics().bindTo(registry);
        new JvmThreadMetrics().bindTo(registry);
        new ClassLoaderMetrics().bindTo(registry);
        new ProcessorMetrics().bindTo(registry);
        new UptimeMetrics().bindTo(registry);
    }

    /** Creates every series the consumer can report, at 0, before the first message: Prometheus then has a
     * starting point, and the first dead letter of a reason (or first message of a topic) is counted too. */
    public void initialise(List<String> topics) {
        for (String topic : topics) {
            recordsCounter(topic);
            endToEndTimer(topic);
        }
        for (MessageVerifier.Problem problem : MessageVerifier.Problem.values()) {
            deadLetterCounter(problem.reason());
        }
    }

    /** The Kafka client's own metrics (records-lag-max, fetch rates, ...), read from the consumer. */
    public void bindKafka(Consumer<?, ?> consumer) {
        new KafkaClientMetrics(consumer).bindTo(registry);
    }

    public void read(String topic) {
        recordsCounter(topic).increment();
    }

    public void deadLetter(String reason) {
        deadLetterCounter(reason).increment();
    }

    private Counter recordsCounter(String topic) {
        return Counter.builder("lab.consumer.records").description("Messages read from Kafka").tag("topic", topic)
                .register(registry);
    }

    private Counter deadLetterCounter(String reason) {
        return Counter.builder("lab.consumer.dead.letters").description("Messages sent to the dead-letter topic")
                .tag("reason", reason).register(registry);
    }

    private Timer endToEndTimer(String topic) {
        return Timer.builder("lab.consumer.end.to.end").description("From the Kafka timestamp until indexed")
                .tag("topic", topic).publishPercentileHistogram().minimumExpectedValue(Duration.ofMillis(10))
                .maximumExpectedValue(Duration.ofMinutes(5)).register(registry);
    }

    public void skipped() {
        skipped.increment();
    }

    public void batchRetried() {
        batchRetries.increment();
    }

    public void bulkWrite(Duration took, int accepted, int rejected) {
        bulk.record(took);
        indexed.increment(accepted);
        indexRejected.increment(rejected);
    }

    /** One indexed message: the time since Kafka stamped it (never negative, should clocks differ). */
    public void endToEnd(String topic, long kafkaTimestampMs, long indexedAtMs) {
        endToEndTimer(topic).record(Duration.ofMillis(Math.max(0, indexedAtMs - kafkaTimestampMs)));
    }

    /** The metrics in Prometheus' text format, as the endpoint serves them. */
    public String scrape() {
        return registry.scrape();
    }

    /** Serves GET /metrics on the port (all interfaces of the container, which publishes none of them). Returns
     * the port, or -1 when turned off (0) or the port is not free. */
    public int serve(int port) {
        if (port <= 0) {
            log.info("Metrics turned off (METRICS_PORT=0)");
            return -1;
        }
        try {
            server = HttpServer.create(new InetSocketAddress(port), 0);
        } catch (IOException e) {
            log.warn("Metrics not served: port {} is not free ({})", port, e.getMessage());
            return -1;
        }
        server.createContext("/metrics", exchange -> {
            byte[] body = scrape().getBytes(StandardCharsets.UTF_8);
            exchange.getResponseHeaders().set("Content-Type", CONTENT_TYPE);
            exchange.sendResponseHeaders(200, body.length);
            try (OutputStream out = exchange.getResponseBody()) {
                out.write(body);
            }
        });
        server.setExecutor(Executors.newSingleThreadExecutor(r -> {
            Thread t = new Thread(r, "metrics");
            t.setDaemon(true);
            return t;
        }));
        server.start();
        log.info("Metrics on port {} at /metrics", port);
        return port;
    }

    public void stop() {
        if (server != null) {
            server.stop(0);
        }
    }
}
