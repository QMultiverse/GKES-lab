package lab.consumer;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import javax.net.ssl.SSLContext;
import javax.net.ssl.TrustManagerFactory;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.GeneralSecurityException;
import java.security.KeyStore;
import java.security.cert.Certificate;
import java.security.cert.CertificateFactory;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;

/**
 * Writes documents to Elasticsearch with one _bulk request per batch, over Java's built-in HTTP client.
 * The outcome says whether the batch must be retried (Elasticsearch busy or failing) or which documents
 * Elasticsearch refused for good (e.g. a field of the wrong type), which are logged and skipped.
 *
 * Secured Elasticsearch: HTTPS, trusting only the given CA certificate (Java's HTTP client also checks the
 * certificate is for the host in the URL), and the username and password on every request (HTTP Basic).
 */
public final class ElasticsearchBulkWriter {

    private final String baseUrl;
    private final ObjectMapper json;
    private final HttpClient http;
    private final String authorization;  // "Basic ..." or null: never logged

    /** Without credentials, trusting Java's own CAs (local runs and tests). */
    public ElasticsearchBulkWriter(String baseUrl, ObjectMapper json) {
        this(baseUrl, null, null, null, json);
    }

    /** username null: no credentials. caCert null: Java's own trusted CAs. */
    public ElasticsearchBulkWriter(String baseUrl, String username, String password, Path caCert, ObjectMapper json) {
        this.baseUrl = baseUrl;
        this.json = json;
        this.authorization = username == null ? null : basicAuthorization(username, password);
        HttpClient.Builder builder = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(5));
        if (caCert != null) {
            builder.sslContext(trusting(caCert));
        }
        this.http = builder.build();
    }

    public static ElasticsearchBulkWriter from(Settings settings, ObjectMapper json) {
        return new ElasticsearchBulkWriter(settings.elasticsearchUrl(), settings.elasticsearchUsername(),
                settings.elasticsearchPassword(), settings.elasticsearchCaCert(), json);
    }

    /** The value of the Authorization header for HTTP Basic authentication. */
    static String basicAuthorization(String username, String password) {
        String pair = username + ":" + (password == null ? "" : password);
        return "Basic " + Base64.getEncoder().encodeToString(pair.getBytes(StandardCharsets.UTF_8));
    }

    /** TLS that trusts only the certificate(s) in the PEM file: the lab CA. */
    static SSLContext trusting(Path caPem) {
        try (InputStream in = Files.newInputStream(caPem)) {
            KeyStore trusted = KeyStore.getInstance(KeyStore.getDefaultType());
            trusted.load(null, null);
            int i = 0;
            for (Certificate ca : CertificateFactory.getInstance("X.509").generateCertificates(in)) {
                trusted.setCertificateEntry("ca-" + i++, ca);
            }
            if (i == 0) {
                throw new IllegalStateException("No certificate in " + caPem);
            }
            TrustManagerFactory trust = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm());
            trust.init(trusted);
            SSLContext tls = SSLContext.getInstance("TLS");
            tls.init(null, trust.getTrustManagers(), null);
            return tls;
        } catch (IOException | GeneralSecurityException e) {
            throw new IllegalStateException("Could not load the CA certificate " + caPem + ": " + e.getMessage(), e);
        }
    }

    /** A request to the path, with the credentials when there are any. */
    private HttpRequest.Builder request(String path, Duration timeout) {
        HttpRequest.Builder builder = HttpRequest.newBuilder(URI.create(baseUrl + path)).timeout(timeout);
        if (authorization != null) {
            builder.header("Authorization", authorization);
        }
        return builder;
    }

    /** A document Elasticsearch refused and that a retry would not fix. */
    public record Rejected(String id, int status, String reason) { }

    /** retry: send the whole batch again later. rejected: refused for good (only when retry is false). */
    public record Outcome(boolean retry, String problem, List<Rejected> rejected) {
        static Outcome ok(List<Rejected> rejected) {
            return new Outcome(false, null, rejected);
        }

        static Outcome retry(String problem) {
            return new Outcome(true, problem, List.of());
        }
    }

    /** Elasticsearch's answer to GET /: 200 once it is up and accepts the credentials (401: it refuses them);
     * -1 when it cannot be reached (including a TLS handshake that fails). */
    public int probe() {
        try {
            return http.send(request("/", Duration.ofSeconds(5)).GET().build(),
                    HttpResponse.BodyHandlers.discarding()).statusCode();
        } catch (IOException e) {
            return -1;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return -1;
        }
    }

    /** True once Elasticsearch answers and accepts the credentials. */
    public boolean isReachable() {
        return probe() == 200;
    }

    public static final String TEMPLATE_NAME = "kafka-messages";

    /** The index template for kafka-messages-* (src/main/resources/index-template.json). */
    static String indexTemplate() {
        try (InputStream in = ElasticsearchBulkWriter.class.getResourceAsStream("/index-template.json")) {
            if (in == null) {
                throw new IllegalStateException("index-template.json is missing from the jar");
            }
            return new String(in.readAllBytes(), StandardCharsets.UTF_8);
        } catch (IOException e) {
            throw new IllegalStateException("Could not read index-template.json", e);
        }
    }

    /**
     * Creates or updates the index template, so every new kafka-messages-* index has its date and number
     * fields mapped from the start (not guessed from the first document). True when Elasticsearch accepted it.
     */
    public boolean putIndexTemplate() {
        HttpRequest request = request("/_index_template/" + TEMPLATE_NAME, Duration.ofSeconds(10))
                .header("Content-Type", "application/json")
                .PUT(HttpRequest.BodyPublishers.ofString(indexTemplate()))
                .build();
        try {
            return http.send(request, HttpResponse.BodyHandlers.discarding()).statusCode() == 200;
        } catch (IOException e) {
            return false;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return false;
        }
    }

    public Outcome write(List<EventTransformer.Document> documents) throws InterruptedException {
        String body;
        try {
            body = bulkBody(documents);
        } catch (JsonProcessingException e) {
            throw new IllegalStateException("Could not serialise a document", e);
        }
        HttpRequest request = request("/_bulk", Duration.ofSeconds(30))
                .header("Content-Type", "application/x-ndjson")
                .POST(HttpRequest.BodyPublishers.ofString(body))
                .build();
        HttpResponse<String> response;
        try {
            response = http.send(request, HttpResponse.BodyHandlers.ofString());
        } catch (IOException e) {
            // e.g. ConnectException, whose message is often empty: name the exception too
            return Outcome.retry("Elasticsearch unreachable: " + e.getClass().getSimpleName()
                    + (e.getMessage() == null ? "" : " " + e.getMessage()));
        }
        return outcome(response.statusCode(), response.body());
    }

    /** The _bulk request body: an action line and a document line per document (NDJSON). */
    String bulkBody(List<EventTransformer.Document> documents) throws JsonProcessingException {
        StringBuilder body = new StringBuilder();
        for (EventTransformer.Document doc : documents) {
            body.append(json.writeValueAsString(
                    json.createObjectNode().set("index",
                            json.createObjectNode().put("_index", doc.index()).put("_id", doc.id()))));
            body.append('\n');
            body.append(json.writeValueAsString(doc.source()));
            body.append('\n');
        }
        return body.toString();
    }

    /** Reads the _bulk response: busy or server errors mean retry; other item errors are rejected documents. */
    Outcome outcome(int status, String responseBody) {
        if (status == 429 || status >= 500) {
            return Outcome.retry("Elasticsearch answered HTTP " + status);
        }
        if (status != 200) {
            return Outcome.retry("Elasticsearch refused the request: HTTP " + status + " " + abbreviate(responseBody));
        }
        JsonNode root;
        try {
            root = json.readTree(responseBody);
        } catch (JsonProcessingException e) {
            return Outcome.retry("Unreadable response from Elasticsearch");
        }
        List<Rejected> rejected = new ArrayList<>();
        if (root.path("errors").asBoolean(false)) {
            for (JsonNode item : root.path("items")) {
                JsonNode result = item.path("index");
                int itemStatus = result.path("status").asInt();
                if (itemStatus == 429 || itemStatus >= 500) {
                    return Outcome.retry("Elasticsearch could not store document " + result.path("_id").asText()
                            + ": HTTP " + itemStatus);
                }
                if (itemStatus >= 300) {
                    rejected.add(new Rejected(result.path("_id").asText(), itemStatus,
                            result.path("error").path("reason").asText("unknown reason")));
                }
            }
        }
        return Outcome.ok(rejected);
    }

    private static String abbreviate(String text) {
        return text == null || text.length() <= 200 ? String.valueOf(text) : text.substring(0, 200) + "...";
    }
}
