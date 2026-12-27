package lab.consumer;

import java.util.Set;

/**
 * Mutation testing switches for the consumer (stage 3 phase 3d; the list: mutation/mutants.json, which a unit
 * test keeps in step with this one). A mutant is a small, deliberate bug, on only when the LAB_MUTANT environment
 * variable names one of these exactly, and only during a mutation run (.\run.ps1 mutation, the lab-mutation job).
 * The gRPC server's mutants and unknown names leave the consumer as it is; App logs a warning when one is on.
 */
public final class Mutants {

    static final Set<String> KNOWN = Set.of(
            "c01-drop-department", "c02-wrong-index", "c03-salary-boundary", "c04-no-expiry-check",
            "c05-no-event-type", "c06-age-as-text");

    private static volatile String active = fromEnvironment(System.getenv("LAB_MUTANT"));

    private Mutants() { }

    static String fromEnvironment(String value) {
        String name = value == null ? "" : value.trim();
        return KNOWN.contains(name) ? name : null;
    }

    /** The consumer mutant switched on, or null. */
    public static String active() {
        return active;
    }

    static boolean on(String name) {
        return name.equals(active);
    }

    /** For unit tests only. */
    static void set(String name) {
        active = name;
    }
}
