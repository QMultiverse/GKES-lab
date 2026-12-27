package lab.consumer;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.Map;

/**
 * Turns one Kafka message into the Elasticsearch document and index name, with the fields the tests expect
 * (the same as the Logstash pipeline this service replaced): numeric salary and age, timestamps, the pipeline
 * name, the event type per topic, the salary category, and the Kafka partition, offset and key.
 * No I/O here, so it is fully unit tested.
 */
public final class EventTransformer {

    public static final String PIPELINE = "kafka-to-elasticsearch";
    static final double HIGH_SALARY_ABOVE = 70_000;

    private static final Map<String, String> EVENT_TYPES = Map.of(
            "employee-events", "employee",
            "system-logs", "system_log",
            "user-actions", "user_action");
    // grpc-employee-events: the gRPC service sends its own event_type (employee_created, ...)
    private static final java.util.Set<String> SALARY_TOPICS = java.util.Set.of(
            "employee-events", "grpc-employee-events");

    private static final DateTimeFormatter TIMESTAMP =
            DateTimeFormatter.ofPattern("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'").withZone(ZoneOffset.UTC);
    private static final DateTimeFormatter INDEX_DATE =
            DateTimeFormatter.ofPattern("yyyy.MM.dd").withZone(ZoneOffset.UTC);

    private final ObjectMapper json;

    public EventTransformer(ObjectMapper json) {
        this.json = json;
    }

    /** The document to index and where. */
    public record Document(String index, String id, ObjectNode source) { }

    /** A message that is not a JSON object: it cannot be indexed. */
    public static final class InvalidMessageException extends Exception {
        InvalidMessageException(String message, Throwable cause) {
            super(message, cause);
        }
    }

    public Document transform(String topic, int partition, long offset, String key, String value, Instant now)
            throws InvalidMessageException {
        ObjectNode doc = parse(value);
        if (Mutants.on("c01-drop-department")) {
            doc.remove("department");
        }

        convertNumber(doc, "salary", false);
        if (!Mutants.on("c06-age-as-text")) {
            convertNumber(doc, "age", true);
        }

        String timestamp = TIMESTAMP.format(now.truncatedTo(ChronoUnit.MILLIS));
        if (!doc.hasNonNull("@timestamp")) {
            doc.put("@timestamp", timestamp);
        }
        doc.put("processed_at", timestamp);
        doc.put("pipeline", PIPELINE);

        String eventType = EVENT_TYPES.get(topic);
        if (eventType != null && !Mutants.on("c05-no-event-type")) {
            doc.put("event_type", eventType);
        }
        JsonNode salary = doc.get("salary");
        if (SALARY_TOPICS.contains(topic) && salary != null && salary.isNumber()) {
            boolean high = Mutants.on("c03-salary-boundary") ? salary.asDouble() >= HIGH_SALARY_ABOVE
                    : salary.asDouble() > HIGH_SALARY_ABOVE;
            doc.put("salary_category", high ? "high" : "standard");
        }

        doc.put("kafka_topic", topic);
        doc.put("kafka_partition", String.valueOf(partition));
        doc.put("kafka_offset", String.valueOf(offset));
        if (key != null) {
            doc.put("kafka_key", key);
        }

        // One index per topic and day; the id makes a re-delivered message overwrite itself, not duplicate
        String index = Mutants.on("c02-wrong-index") ? "kafka-messages-" + INDEX_DATE.format(now)
                : "kafka-messages-" + topic + "-" + INDEX_DATE.format(now);
        String id = topic + "-" + partition + "-" + offset;
        return new Document(index, id, doc);
    }

    private ObjectNode parse(String value) throws InvalidMessageException {
        if (value == null) {
            throw new InvalidMessageException("empty message", null);
        }
        try {
            JsonNode node = json.readTree(value);
            if (node instanceof ObjectNode object) {
                return object;
            }
            throw new InvalidMessageException("not a JSON object: " + abbreviate(value), null);
        } catch (JsonProcessingException e) {
            throw new InvalidMessageException("not valid JSON: " + abbreviate(value), e);
        }
    }

    /** Producers may send numbers as text (Robot Framework does): store them as numbers. */
    private static void convertNumber(ObjectNode doc, String field, boolean integer) {
        JsonNode node = doc.get(field);
        if (node == null || node.isNull()) {
            return;
        }
        double number;
        if (node.isNumber()) {
            number = node.asDouble();
        } else if (node.isTextual()) {
            try {
                number = Double.parseDouble(node.asText().trim());
            } catch (NumberFormatException e) {
                return; // left as it is, like Logstash does when a conversion fails
            }
        } else {
            return;
        }
        if (integer) {
            doc.put(field, (long) number);
        } else {
            doc.put(field, number);
        }
    }

    private static String abbreviate(String value) {
        return value.length() <= 80 ? value : value.substring(0, 80) + "...";
    }
}
