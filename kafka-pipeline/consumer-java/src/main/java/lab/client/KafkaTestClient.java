package lab.client;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.apache.kafka.clients.CommonClientConfigs;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.clients.producer.RecordMetadata;
import org.apache.kafka.common.PartitionInfo;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.config.SslConfigs;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.serialization.ByteArrayDeserializer;
import org.apache.kafka.common.serialization.ByteArraySerializer;

import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.PrintStream;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Properties;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;

/**
 * The Robot tests' Kafka client: the Robot keywords (KafkaLibrary.py) call it to send messages to Kafka and to
 * read them back, so the tests talk to Kafka through Java, as the platform's own services do.
 *
 *   java -cp kafka-es-consumer.jar lab.client.KafkaTestClient produce   < request.json
 *   java -cp kafka-es-consumer.jar lab.client.KafkaTestClient read      < request.json
 *
 * The request is JSON on standard input, the answer JSON on standard output, and problems go to standard error
 * with exit code 1 (2 for a bad request). Nothing secret is on the command line: the signing secret comes from
 * the KAFKA_HMAC_SECRET environment variable.
 *
 * Every request names the connection: {"bootstrap": "localhost:9092", "ca": ".../ca.crt",
 * "keystore": ".../robot-tests.pem"}: TLS, the broker's certificate checked against the CA, and the client's
 * key and certificate (its identity for Kafka's permissions).
 *
 * produce: {"messages": [{"topic": "...", "key": null, "value": "{...}", "problem": null}, ...]}
 *          problem: tampered | unsigned | wrong secret | expired (TestMessages), for the negative tests.
 *          Answer: {"sent": [{"topic": "...", "partition": 0, "offset": 42}, ...]}
 * read:    {"topic": "...", "test_id": "tc022-...", "count": 1, "timeout_ms": 60000}
 *          Reads the topic from the beginning (all partitions, no consumer group) until it has found count
 *          messages (with test_id: only the JSON messages whose test_id is that) or the time is up.
 *          Answer: {"records": [{"topic", "partition", "offset", "key", "value", "headers": {...}}, ...]}
 */
public final class KafkaTestClient {

    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Duration POLL = Duration.ofMillis(500);

    private KafkaTestClient() {
    }

    public static void main(String[] args) {
        // Only warnings from the Kafka client, on standard error: standard output carries the answer
        System.setProperty("org.slf4j.simpleLogger.defaultLogLevel", "warn");
        System.setProperty("org.slf4j.simpleLogger.logFile", "System.err");
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), true, StandardCharsets.UTF_8);
        try {
            if (args.length != 1) {
                throw new IllegalArgumentException("Say what to do: produce or read (the request on standard input)");
            }
            JsonNode request = JSON.readTree(new String(System.in.readAllBytes(), StandardCharsets.UTF_8));
            if (request == null || !request.isObject()) {
                throw new IllegalArgumentException("The request on standard input must be a JSON object");
            }
            JsonNode answer = switch (args[0]) {
                case "produce" -> produce(request, System.getenv("KAFKA_HMAC_SECRET"));
                case "read" -> read(request);
                default -> throw new IllegalArgumentException("Unknown command '" + args[0] + "': use produce or read");
            };
            out.println(JSON.writeValueAsString(answer));
            System.exit(0);
        } catch (IllegalArgumentException e) {
            System.err.println("kafka-test-client: " + e.getMessage());
            System.exit(2);
        } catch (Exception e) {
            System.err.println("kafka-test-client: " + e.getClass().getSimpleName() + ": " + e.getMessage());
            System.exit(1);
        }
    }

    /** TLS to Kafka with the client's certificate, as named in the request. */
    static Properties connection(JsonNode request) {
        Properties props = new Properties();
        props.put(CommonClientConfigs.BOOTSTRAP_SERVERS_CONFIG, required(request, "bootstrap"));
        props.put(CommonClientConfigs.SECURITY_PROTOCOL_CONFIG, "SSL");
        props.put(SslConfigs.SSL_TRUSTSTORE_TYPE_CONFIG, "PEM");
        props.put(SslConfigs.SSL_TRUSTSTORE_LOCATION_CONFIG, required(request, "ca"));
        props.put(SslConfigs.SSL_KEYSTORE_TYPE_CONFIG, "PEM");
        props.put(SslConfigs.SSL_KEYSTORE_LOCATION_CONFIG, required(request, "keystore"));
        // The broker's certificate must be for the name connected to (localhost): Kafka's default, stated here
        props.put(SslConfigs.SSL_ENDPOINT_IDENTIFICATION_ALGORITHM_CONFIG, "https");
        return props;
    }

    static Properties producerProperties(JsonNode request) {
        Properties props = connection(request);
        props.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        props.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, ByteArraySerializer.class.getName());
        props.put(ProducerConfig.ACKS_CONFIG, "all");
        // Fail within seconds when Kafka is not there, rather than waiting a minute
        props.put(ProducerConfig.MAX_BLOCK_MS_CONFIG, "15000");
        props.put(ProducerConfig.REQUEST_TIMEOUT_MS_CONFIG, "10000");
        props.put(ProducerConfig.DELIVERY_TIMEOUT_MS_CONFIG, "30000");
        return props;
    }

    static Properties consumerProperties(JsonNode request) {
        Properties props = connection(request);
        props.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        props.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, ByteArrayDeserializer.class.getName());
        // No consumer group: partitions are assigned by hand and nothing is committed
        props.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");
        props.put(ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest");
        return props;
    }

    static JsonNode produce(JsonNode request, String secret) throws Exception {
        if (secret == null || secret.isBlank()) {
            throw new IllegalArgumentException("No signing secret: set KAFKA_HMAC_SECRET");
        }
        JsonNode messages = request.get("messages");
        if (messages == null || !messages.isArray() || messages.isEmpty()) {
            throw new IllegalArgumentException("produce needs \"messages\": a list of {topic, key, value, problem}");
        }
        TestMessages factory = new TestMessages(secret);
        Instant now = Instant.now();
        List<ProducerRecord<byte[], byte[]>> records = new ArrayList<>();
        for (JsonNode message : messages) {
            records.add(factory.record(required(message, "topic"), text(message, "key"), required(message, "value"),
                    TestMessages.Problem.parse(text(message, "problem")), now));
        }
        ArrayNode sent = JSON.createArrayNode();
        try (KafkaProducer<byte[], byte[]> producer = new KafkaProducer<>(producerProperties(request))) {
            List<Future<RecordMetadata>> futures = new ArrayList<>();
            for (var record : records) {
                futures.add(producer.send(record));
            }
            for (Future<RecordMetadata> future : futures) {
                RecordMetadata metadata = future.get(30, TimeUnit.SECONDS);
                sent.addObject()
                        .put("topic", metadata.topic())
                        .put("partition", metadata.partition())
                        .put("offset", metadata.offset());
            }
        }
        ObjectNode answer = JSON.createObjectNode();
        answer.set("sent", sent);
        return answer;
    }

    static JsonNode read(JsonNode request) {
        String topic = required(request, "topic");
        String testId = text(request, "test_id");
        int count = request.path("count").asInt(1);
        long timeoutMs = request.path("timeout_ms").asLong(5000);
        ArrayNode found = JSON.createArrayNode();
        try (KafkaConsumer<byte[], byte[]> consumer = new KafkaConsumer<>(consumerProperties(request))) {
            List<PartitionInfo> infos = consumer.partitionsFor(topic, Duration.ofSeconds(15));
            if (infos == null || infos.isEmpty()) {
                throw new IllegalStateException("Topic " + topic + " not found");
            }
            List<TopicPartition> partitions = infos.stream()
                    .map(info -> new TopicPartition(topic, info.partition())).toList();
            consumer.assign(partitions);
            consumer.seekToBeginning(partitions);
            long deadline = System.currentTimeMillis() + timeoutMs;
            while (found.size() < count && System.currentTimeMillis() < deadline) {
                for (ConsumerRecord<byte[], byte[]> record : consumer.poll(POLL)) {
                    if (matches(record.value(), testId)) {
                        found.add(describe(record));
                        if (found.size() >= count) {
                            break;
                        }
                    }
                }
            }
        }
        ObjectNode answer = JSON.createObjectNode();
        answer.set("records", found);
        return answer;
    }

    /** With no test_id every message matches; otherwise only a JSON object whose test_id is that one. */
    static boolean matches(byte[] value, String testId) {
        if (testId == null) {
            return true;
        }
        if (value == null) {
            return false;
        }
        try {
            JsonNode node = JSON.readTree(value);
            return node != null && node.isObject() && testId.equals(node.path("test_id").asText(null));
        } catch (IOException e) {
            return false; // not JSON: not one of the test's messages
        }
    }

    private static ObjectNode describe(ConsumerRecord<byte[], byte[]> record) {
        ObjectNode node = JSON.createObjectNode()
                .put("topic", record.topic())
                .put("partition", record.partition())
                .put("offset", record.offset())
                .put("key", record.key() == null ? null : new String(record.key(), StandardCharsets.UTF_8))
                .put("value", record.value() == null ? null : new String(record.value(), StandardCharsets.UTF_8));
        ObjectNode headers = node.putObject("headers");
        for (Header header : record.headers()) {
            // The last value of a header wins, as Kafka's lastHeader does
            headers.put(header.key(), header.value() == null ? null : new String(header.value(), StandardCharsets.UTF_8));
        }
        return node;
    }

    private static String required(JsonNode node, String field) {
        String value = text(node, field);
        if (value == null || value.isBlank()) {
            throw new IllegalArgumentException("The request needs \"" + field + "\"");
        }
        return value;
    }

    private static String text(JsonNode node, String field) {
        JsonNode value = node.get(field);
        return value == null || value.isNull() ? null : value.asText();
    }
}
