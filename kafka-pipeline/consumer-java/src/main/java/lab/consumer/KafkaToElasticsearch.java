package lab.consumer;

import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRebalanceListener;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.ConsumerRecords;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.errors.WakeupException;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.nio.file.Files;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Properties;

/**
 * The consumer loop: poll a batch from Kafka, transform it, bulk-index it, and only then commit the offsets.
 * If Elasticsearch cannot take the batch, the consumer goes back to the batch's first offsets and tries again
 * after a pause, so no message is lost (at-least-once; document ids make re-deliveries overwrite, not duplicate).
 */
public final class KafkaToElasticsearch implements Runnable {

    private static final Logger log = LoggerFactory.getLogger(KafkaToElasticsearch.class);
    private static final Duration POLL = Duration.ofSeconds(1);
    private static final long MAX_BACKOFF_MS = 30_000;

    private final Settings settings;
    private final EventTransformer transformer;
    private final ElasticsearchBulkWriter writer;
    private final KafkaConsumer<String, String> consumer;
    private volatile boolean running = true;

    public KafkaToElasticsearch(Settings settings, EventTransformer transformer, ElasticsearchBulkWriter writer) {
        this.settings = settings;
        this.transformer = transformer;
        this.writer = writer;
        this.consumer = new KafkaConsumer<>(consumerProperties(settings));
    }

    static Properties consumerProperties(Settings settings) {
        Properties props = new Properties();
        props.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, settings.bootstrapServers());
        props.put(ConsumerConfig.GROUP_ID_CONFIG, settings.groupId());
        props.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        props.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        // New group: start from the oldest message. Offsets are committed by hand, after indexing.
        props.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        props.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        props.put(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, "500");
        return props;
    }

    @Override
    public void run() {
        long backoff = 1_000;
        try {
            consumer.subscribe(settings.topics(), new ReadyWhenAssigned());
            log.info("Consuming {} as group '{}', indexing into {}",
                    settings.topics(), settings.groupId(), settings.elasticsearchUrl());
            while (running) {
                ConsumerRecords<String, String> records = consumer.poll(POLL);
                if (records.isEmpty()) {
                    continue;
                }
                if (process(records)) {
                    consumer.commitSync();
                    backoff = 1_000;
                } else {
                    rewind(records);
                    log.info("Retrying the batch in {} s", backoff / 1000);
                    Thread.sleep(backoff);
                    backoff = Math.min(backoff * 2, MAX_BACKOFF_MS);
                }
            }
        } catch (WakeupException e) {
            if (running) {
                throw e;
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        } finally {
            consumer.close();
            log.info("Consumer closed");
        }
    }

    /** True when the batch is done (indexed, or skipped for good); false when it must be retried. */
    private boolean process(ConsumerRecords<String, String> records) throws InterruptedException {
        Instant now = Instant.now();
        List<EventTransformer.Document> documents = new ArrayList<>(records.count());
        for (ConsumerRecord<String, String> record : records) {
            try {
                documents.add(transformer.transform(record.topic(), record.partition(), record.offset(),
                        record.key(), record.value(), now));
            } catch (EventTransformer.InvalidMessageException e) {
                log.warn("Skipped {}-{} offset {}: {}", record.topic(), record.partition(), record.offset(),
                        e.getMessage());
            }
        }
        if (documents.isEmpty()) {
            return true;
        }
        ElasticsearchBulkWriter.Outcome outcome = writer.write(documents);
        if (outcome.retry()) {
            log.warn("Batch of {} not indexed: {}", documents.size(), outcome.problem());
            return false;
        }
        for (ElasticsearchBulkWriter.Rejected r : outcome.rejected()) {
            log.warn("Elasticsearch rejected {} (HTTP {}): {}", r.id(), r.status(), r.reason());
        }
        log.info("Indexed {} of {} messages", documents.size() - outcome.rejected().size(), records.count());
        return true;
    }

    /** Back to the first offset of the batch on each partition, so the next poll returns it again. */
    private void rewind(ConsumerRecords<String, String> records) {
        Map<TopicPartition, Long> first = new HashMap<>();
        for (ConsumerRecord<String, String> record : records) {
            first.merge(new TopicPartition(record.topic(), record.partition()), record.offset(), Math::min);
        }
        first.forEach(consumer::seek);
    }

    /** Called from the shutdown hook: ends the loop, interrupting a poll in progress. */
    public void stop() {
        running = false;
        consumer.wakeup();
    }

    /** Writes the ready file (the Docker health check) once Kafka has given this consumer its partitions. */
    private final class ReadyWhenAssigned implements ConsumerRebalanceListener {
        @Override
        public void onPartitionsAssigned(Collection<TopicPartition> partitions) {
            log.info("Assigned {} partitions", partitions.size());
            try {
                Files.writeString(settings.readyFile(), Instant.now().toString());
            } catch (IOException e) {
                log.warn("Could not write the ready file {}: {}", settings.readyFile(), e.getMessage());
            }
        }

        @Override
        public void onPartitionsRevoked(Collection<TopicPartition> partitions) {
            // Nothing to do: offsets are committed after every indexed batch
        }
    }
}
