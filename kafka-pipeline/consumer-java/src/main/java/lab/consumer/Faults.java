package lab.consumer;

/**
 * The chaos benchmark's consumer fault (stage 3 phase 3c; chaos/__init__.py lists them all): with
 * LAB_FAULT=consumer-slow:<ms> the consumer waits that long before each bulk write to Elasticsearch, as a slow
 * consumer would. Off unless LAB_FAULT names it; other faults and unknown text change nothing.
 */
public final class Faults {

    private static final long DELAY_MS = delayMs(System.getenv("LAB_FAULT"));

    private Faults() { }

    static long delayMs(String fault) {
        String text = fault == null ? "" : fault.trim();
        if (!text.startsWith("consumer-slow:")) {
            return 0;
        }
        try {
            double ms = Double.parseDouble(text.substring("consumer-slow:".length()));
            return ms > 0 && ms <= 60_000 ? (long) ms : 0;
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    /** The delay before each bulk write, in milliseconds (0: no fault). */
    public static long bulkDelayMs() {
        return DELAY_MS;
    }
}
