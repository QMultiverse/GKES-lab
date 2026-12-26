package lab.consumer;

import org.junit.jupiter.api.Test;

import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

class ConsumerMetricsTest {

    @Test
    void countsUseThePrometheusNamesTheDashboardsQuery() {
        ConsumerMetrics metrics = new ConsumerMetrics();
        metrics.read("employee-events");
        metrics.read("employee-events");
        metrics.deadLetter("bad-signature");
        metrics.skipped();
        metrics.batchRetried();
        metrics.bulkWrite(Duration.ofMillis(40), 5, 1);
        metrics.endToEnd("employee-events", 1_000, 1_250);

        String text = metrics.scrape();
        assertTrue(text.contains("lab_consumer_records_total{topic=\"employee-events\"} 2.0"), text);
        assertTrue(text.contains("lab_consumer_dead_letters_total{reason=\"bad-signature\"} 1.0"), text);
        assertTrue(text.contains("lab_consumer_indexed_total 5.0"), text);
        assertTrue(text.contains("lab_consumer_index_rejected_total 1.0"), text);
        assertTrue(text.contains("lab_consumer_skipped_total 1.0"), text);
        assertTrue(text.contains("lab_consumer_batch_retries_total 1.0"), text);
        assertTrue(text.contains("lab_consumer_bulk_seconds_bucket{"), text);
        assertTrue(text.contains("lab_consumer_end_to_end_seconds_count{topic=\"employee-events\"} 1"), text);
        assertTrue(text.contains("jvm_memory_used_bytes"), text);
    }

    @Test
    void everySeriesStartsAtZeroBeforeTheFirstMessage() {
        ConsumerMetrics metrics = new ConsumerMetrics();
        metrics.initialise(java.util.List.of("employee-events", "system-logs"));
        String text = metrics.scrape();
        for (String reason : new String[] {"unsigned", "unknown-key", "expired", "bad-signature"}) {
            assertTrue(text.contains("lab_consumer_dead_letters_total{reason=\"" + reason + "\"} 0.0"), reason);
        }
        assertTrue(text.contains("lab_consumer_records_total{topic=\"system-logs\"} 0.0"), text);
        assertTrue(text.contains("lab_consumer_end_to_end_seconds_count{topic=\"employee-events\"} 0"), text);
    }

    @Test
    void aClockAheadOfKafkaNeverGivesANegativeTime() {
        ConsumerMetrics metrics = new ConsumerMetrics();
        metrics.endToEnd("system-logs", 2_000, 1_000);
        assertTrue(metrics.scrape().contains("lab_consumer_end_to_end_seconds_sum{topic=\"system-logs\"} 0.0"));
    }

    @Test
    void servesTheMetricsOverHttpOrStaysOff() throws Exception {
        ConsumerMetrics metrics = new ConsumerMetrics();
        assertEquals(-1, metrics.serve(0));
        int port;
        try (ServerSocket free = new ServerSocket(0)) {
            port = free.getLocalPort();
        }
        assertEquals(port, metrics.serve(port));
        try {
            HttpResponse<String> response = HttpClient.newHttpClient().send(
                    HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/metrics")).build(),
                    HttpResponse.BodyHandlers.ofString());
            assertEquals(200, response.statusCode());
            assertTrue(response.headers().firstValue("Content-Type").orElse("").startsWith("text/plain"));
            assertTrue(response.body().contains("lab_consumer_indexed_total"));
            assertEquals(-1, new ConsumerMetrics().serve(port), "a taken port: the consumer runs on without");
        } finally {
            metrics.stop();
        }
    }
}
