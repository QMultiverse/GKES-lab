"""
The chaos benchmark's faults (stage 3 phase 3c, docs/design/stage-3-machine-learning.md section 15).

A fault is LAB_FAULT=<scenario>:<intensity>, e.g. es-pause:30. It is off in every job but lab-chaos (and
.\\run.ps1 test ... with LAB_FAULT set by hand), recorded in telemetry as build.fault_injection, and labels the
build with the component at fault, so ML can be scored on builds where the answer is known.

    delays      the gRPC server (grpc-slow) and the consumer (consumer-slow) read LAB_FAULT themselves
    the rest    python -m chaos before | during | after, run by run.ps1 around the tests: docker pause, docker
                update --cpus, a flood of bad messages, memory held by a helper process
"""

SCENARIOS = {
    "consumer-slow":     {"component": "consumer", "unit": "ms", "intensities": [200, 1000],
                          "how": "the consumer waits this long before each bulk write"},
    "grpc-slow":         {"component": "grpc", "unit": "ms", "intensities": [50, 300],
                          "how": "the gRPC server waits this long on each call"},
    "es-pause":          {"component": "elasticsearch", "unit": "s", "intensities": [10, 30],
                          "how": "docker pause lab-elasticsearch, 30 s into the tests, for this long"},
    "es-starved":        {"component": "elasticsearch", "unit": "CPUs", "intensities": [0.5, 0.25],
                          "how": "docker update --cpus: Elasticsearch gets this many CPUs for the run"},
    "kafka-pause":       {"component": "kafka", "unit": "s", "intensities": [5, 15],
                          "how": "docker pause lab-kafka, 30 s into the tests, for this long"},
    "dead-letter-flood": {"component": "consumer", "unit": "messages", "intensities": [50, 500],
                          "how": "this many unsigned and expired messages, sent as the tests start"},
    "host-memory":       {"component": "host", "unit": "GB", "intensities": [4, 8],
                          "how": "a helper process holds this much memory for the run (always leaving 1.5 GB free)"},
}


class FaultError(ValueError):
    pass


def parse(text):
    """(scenario, intensity) from 'es-pause:30'; None for '', 'none' or unset."""
    text = (text or "").strip()
    if not text or text == "none":
        return None
    scenario, _, value = text.partition(":")
    if scenario not in SCENARIOS:
        raise FaultError(f"unknown fault '{scenario}': use one of {', '.join(SCENARIOS)}")
    try:
        intensity = float(value)
    except ValueError:
        raise FaultError(f"'{text}': the intensity after ':' must be a number "
                         f"({SCENARIOS[scenario]['unit']}, e.g. {SCENARIOS[scenario]['intensities'][0]})") from None
    if intensity <= 0:
        raise FaultError(f"'{text}': the intensity must be above 0")
    return scenario, intensity


def component(text):
    """The component a fault label points at, for scoring root-cause ranking."""
    parsed = parse(text)
    return SCENARIOS[parsed[0]]["component"] if parsed else None


def all_faults():
    """Every scenario at both intensities: lab-chaos's choices."""
    return [f"{s}:{i:g}" for s, spec in SCENARIOS.items() for i in spec["intensities"]]


def delay_ms(scenario, environ=None):
    """The delay a service should add for its scenario (grpc-slow, consumer-slow), or 0."""
    import os
    try:
        parsed = parse((environ if environ is not None else os.environ).get("LAB_FAULT"))
    except FaultError:
        return 0
    return parsed[1] if parsed and parsed[0] == scenario else 0
