package lab.consumer;

import org.apache.kafka.clients.CommonClientConfigs;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRebalanceListener;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.ConsumerRecords;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.clients.producer.RecordMetadata;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.config.SslConfigs;
import org.apache.kafka.common.errors.WakeupException;
import org.apache.kafka.common.header.internals.RecordHeaders;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.Future;

/**
 * The consumer loop: poll a batch from Kafka, transform it, bulk-index it, and only then commit the offsets.
 * If Elasticsearch cannot take the batch, the consumer goes back to the batch's first offsets and tries again
 * after a pause, so no message is lost (at-least-once; document ids make re-deliveries overwrite, not duplicate).
 *
 * Every message must be signed (MessageVerifier). One that is not, or whose signature is wrong or too old, is
 * not indexed: it is copied to the dead-letter topic, with headers saying why and where it came from.
 */
public final class KafkaToElasticsearch implements Runnable {

    private static final Logger log = LoggerFactory.getLogger(KafkaToElasticsearch.class);
    private static final Duration POLL = Duration.ofSeconds(1);
    private static final long MAX_BACKOFF_MS = 30_000;

    private final Settings settings;
    private final EventTransformer transformer;
    private final ElasticsearchBulkWriter writer;
    private final MessageVerifier verifier;
    // Bytes, not text: the signature covers exactly the bytes the producer sent
    private final KafkaConsumer<byte[], byte[]> consumer;
    private final KafkaProducer<byte[], byte[]> deadLetters;
    private final ConsumerMetrics metrics;
    private volatile boolean running = true;

    public KafkaToElasticsearch(Settings settings, EventTransformer transformer, ElasticsearchBulkWriter writer,
                                ConsumerMetrics metrics) {
        this.settings = settings;
        this.transformer = transformer;
        this.writer = writer;
        this.metrics = metrics;
        this.verifier = new MessageVerifier(settings.hmacSecret(), settings.maxMessageAge());
        this.consumer = new KafkaConsumer<>(consumerProperties(settings));
        this.deadLetters = new KafkaProducer<>(producerProperties(settings));
        metrics.bindKafka(consumer);
    }

    /** TLS to Kafka: the broker's certificate checked against the CA, this consumer's own certificate sent. */
    static void addSecurity(Properties props, Settings settings) {
        props.put(CommonClientConfigs.SECURITY_PROTOCOL_CONFIG, settings.kafkaSecurityProtocol());
        if (settings.kafkaSslCaCert() != null) {
            props.put(SslConfigs.SSL_TRUSTSTORE_TYPE_CONFIG, "PEM");
            props.put(SslConfigs.SSL_TRUSTSTORE_LOCATION_CONFIG, settings.kafkaSslCaCert().toString());
        }
        if (settings.kafkaSslKeystore() != null) {
            props.put(SslConfigs.SSL_KEYSTORE_TYPE_CONFIG, "PEM");
            props.put(SslConfigs.SSL_KEYSTORE_LOCATION_CONFIG, settings.kafkaSslKeystore().toString());
        }
    }

    static Properties producerProperties(Settings settings) {
        Properties props = new Properties();
        props.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, settings.bootstrapServers());
        props.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        props.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        props.put(ProducerConfig.ACKS_CONFIG, "all");
        addSecurity(props, settings);
        return props;
    }

    static Properties consumerProperties(Settings settings) {
        Properties props = new Properties();
        props.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, settings.bootstrapServers());
        props.put(ConsumerConfig.GROUP_ID_CONFIG, settings.groupId());
        props.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        props.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        // New group: start from the oldest message. Offsets are committed by hand, after indexing.
        props.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        props.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        props.put(ConsumerConfig.MAX_POLL_RECORDS_CONFIG, "500");
        addSecurity(props, settings);
        return props;
    }

    @Override
    public void run() {
        long backoff = 1_000;
        try {
            consumer.subscribe(settings.topics(), new ReadyWhenAssigned());
            log.info("Consuming {} as group '{}', indexing into {}; unsigned or badly signed messages go to {}",
                    settings.topics(), settings.groupId(), settings.elasticsearchUrl(), settings.deadLetterTopic());
            while (running) {
                ConsumerRecords<byte[], byte[]> records = consumer.poll(POLL);
                if (records.isEmpty()) {
                    continue;
                }
                if (process(records)) {
                    consumer.commitSync();
                    backoff = 1_000;
                } else {
                    metrics.batchRetried();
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
            deadLetters.close();
            log.info("Consumer closed");
        }
    }

    /** True when the batch is done (indexed, or skipped for good); false when it must be retried. */
    private boolean process(ConsumerRecords<byte[], byte[]> records) throws InterruptedException {
        Instant now = Instant.now();
        List<EventTransformer.Document> documents = new ArrayList<>(records.count());
        List<ConsumerRecord<byte[], byte[]>> sources = new ArrayList<>(records.count());  // each document's message
        List<Future<RecordMetadata>> rejected = new ArrayList<>();
        List<String> reasons = new ArrayList<>();
        for (ConsumerRecord<byte[], byte[]> record : records) {
            metrics.read(record.topic());
            MessageVerifier.Problem problem = verifier.check(record.topic(), record.key(), record.value(),
                    record.headers(), now);
            if (problem != null) {
                log.warn("Rejected {}-{} offset {}: {}; sent to {}", record.topic(), record.partition(),
                        record.offset(), problem.reason(), settings.deadLetterTopic());
                rejected.add(deadLetters.send(deadLetter(settings.deadLetterTopic(), record, problem)));
                reasons.add(problem.reason());
                continue;
            }
            try {
                documents.add(transformer.transform(record.topic(), record.partition(), record.offset(),
                        text(record.key()), text(record.value()), now));
                sources.add(record);
            } catch (EventTransformer.InvalidMessageException e) {
                log.warn("Skipped {}-{} offset {}: {}", record.topic(), record.partition(), record.offset(),
                        e.getMessage());
                metrics.skipped();
            }
        }
        try {
            for (Future<RecordMetadata> sent : rejected) {
                sent.get();
            }
        } catch (ExecutionException e) {
            log.warn("Could not write to the dead-letter topic {}: {}", settings.deadLetterTopic(),
                    e.getCause().getMessage());
            return false;
        }
        reasons.forEach(metrics::deadLetter);
        if (documents.isEmpty()) {
            return true;
        }
        long started = System.nanoTime();
        if (Faults.bulkDelayMs() > 0) {
            Thread.sleep(Faults.bulkDelayMs());  // chaos benchmark only: LAB_FAULT=consumer-slow:<ms>
        }
        ElasticsearchBulkWriter.Outcome outcome = writer.write(documents);
        Duration took = Duration.ofNanos(System.nanoTime() - started);
        if (outcome.retry()) {
            log.warn("Batch of {} not indexed: {}", documents.size(), outcome.problem());
            return false;
        }
        Set<String> refused = new HashSet<>();
        for (ElasticsearchBulkWriter.Rejected r : outcome.rejected()) {
            log.warn("Elasticsearch rejected {} (HTTP {}): {}", r.id(), r.status(), r.reason());
            refused.add(r.id());
        }
        metrics.bulkWrite(took, documents.size() - outcome.rejected().size(), outcome.rejected().size());
        long indexedAt = System.currentTimeMillis();
        for (int i = 0; i < documents.size(); i++) {
            if (!refused.contains(documents.get(i).id())) {
                metrics.endToEnd(sources.get(i).topic(), sources.get(i).timestamp(), indexedAt);
            }
        }
        log.info("Indexed {} of {} messages", documents.size() - outcome.rejected().size(), records.count());
        return true;
    }

    /** The rejected message as it was, plus why it was rejected and where it came from. */
    static ProducerRecord<byte[], byte[]> deadLetter(String topic, ConsumerRecord<byte[], byte[]> record,
                                                    MessageVerifier.Problem problem) {
        RecordHeaders headers = new RecordHeaders(record.headers().toArray());
        headers.add("x-dlq-reason", problem.reason().getBytes(StandardCharsets.UTF_8));
        headers.add("x-original-topic", record.topic().getBytes(StandardCharsets.UTF_8));
        headers.add("x-original-partition", String.valueOf(record.partition()).getBytes(StandardCharsets.UTF_8));
        headers.add("x-original-offset", String.valueOf(record.offset()).getBytes(StandardCharsets.UTF_8));
        return new ProducerRecord<>(topic, null, record.key(),
                record.value(), headers);
    }

    private static String text(byte[] bytes) {
        return bytes == null ? null : new String(bytes, StandardCharsets.UTF_8);
    }

    /** Back to the first offset of the batch on each partition, so the next poll returns it again. */
    private void rewind(ConsumerRecords<byte[], byte[]> records) {
        Map<TopicPartition, Long> first = new HashMap<>();
        for (ConsumerRecord<byte[], byte[]> record : records) {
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
