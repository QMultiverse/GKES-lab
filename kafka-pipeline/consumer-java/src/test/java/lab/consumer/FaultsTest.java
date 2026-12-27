package lab.consumer;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

/** The consumer-slow chaos fault: only LAB_FAULT=consumer-slow:<ms> adds a delay. */
class FaultsTest {

    @Test
    void onlyItsOwnFaultAddsADelay() {
        assertEquals(1000, Faults.delayMs("consumer-slow:1000"));
        assertEquals(200, Faults.delayMs(" consumer-slow:200 "));
        assertEquals(0, Faults.delayMs(null));
        assertEquals(0, Faults.delayMs("grpc-slow:300"));
        assertEquals(0, Faults.delayMs("consumer-slow:x"));
        assertEquals(0, Faults.delayMs("consumer-slow:-5"));
        assertEquals(0, Faults.delayMs("consumer-slow:600000"));  // more than a minute: refused
    }

    @Test
    void offByDefault() {
        assertEquals(0, Faults.bulkDelayMs());
    }
}
