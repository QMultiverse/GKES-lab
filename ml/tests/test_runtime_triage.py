"""
Tests for stage 3 phase 3e: run time and timeouts (UC7) and failure triage (UC8).

    .venv\\Scripts\\python.exe -m unittest discover -s ml\\tests -t .
"""

import unittest

from ml import runtime, triage
from ml.tests.helpers import doc


class SimulateTest(unittest.TestCase):
    def test_a_free_process_takes_the_next_test(self):
        self.assertEqual(runtime.simulate([4, 3, 2, 1], 1), 10)
        self.assertEqual(runtime.simulate([4, 3, 2, 1], 2), 5)   # 4+1 and 3+2
        self.assertEqual(runtime.simulate([4, 3, 2, 1], 8), 4)

    def test_schedule_measures_setup_and_keeps_end_to_end_in_order(self):
        build = doc(1)
        build["tests"].append({**build["tests"][0], "suite": "End to end", "test_id": "e1", "elapsed_s": 5.0,
                               "xray_key": "SCRUM-90"})
        build["build"]["suite_elapsed"]["End to end"] = 6.0
        result = runtime.schedule(build)
        self.assertEqual(set(result), {1, 2, 4, 8})
        # the end-to-end suite (5 s of tests and 1 s of setup) never gets faster than 6 s
        self.assertGreaterEqual(result[8]["median"], 6.0)
        self.assertGreaterEqual(result[1]["median"], result[8]["median"])


class ModelTest(unittest.TestCase):
    def history(self, n=12):
        return [doc(b, jitter=0.5) for b in range(1, n + 1)]

    def test_collecting_until_enough_builds(self):
        result = runtime.assess(doc(5), self.history(4))
        self.assertEqual(result["status"], "collecting")
        self.assertIn(1, result["schedule"])

    def test_predictions_are_ranges_around_the_usual_time(self):
        model = runtime.fit(self.history())
        predicted = runtime.predict(model, ["SCRUM-59", "SCRUM-404"])
        self.assertEqual(list(predicted), ["SCRUM-59"])  # no history, no prediction
        low, middle, high = predicted["SCRUM-59"]
        self.assertTrue(low <= middle <= high)
        self.assertTrue(low <= 3.0 <= high, predicted)

    def test_a_much_slower_test_falls_outside(self):
        target = doc(13, jitter=0.5)
        for t in target["tests"]:
            if t["xray_key"] == "SCRUM-59":
                t["elapsed_s"] = 30.0
        result = runtime.assess(target, self.history())
        self.assertEqual(result["status"], "predicted")
        self.assertEqual([o["test"] for o in result["outside"]], ["SCRUM-59"])

    def test_rolling_evaluation(self):
        result = runtime.evaluate(self.history(10))
        self.assertGreater(result["predictions"], 0)
        self.assertTrue(0 <= result["coverage"] <= 1)
        self.assertIn("baseline_median_error", result)

    def test_timeout_proposal(self):
        found = runtime.timeouts([doc(b, wait=w) for b, w in ((1, 2.0), (2, 3.0), (3, 7.0))],
                                 {"Wait For Kafka Messages In Elasticsearch": 60})
        self.assertEqual(found[0]["max_s"], 7.0)
        self.assertEqual(found[0]["proposed_s"], 25)  # 3 x 7 s, rounded up to 5 s
        self.assertIn("now 60 s", found[0]["text"])


class TriageTest(unittest.TestCase):
    def test_normalise(self):
        self.assertEqual(triage.normalise("Timed out after 5000 ms at 10.0.0.5:9092 in C:\\lab\\x.py"),
                         "timed out after num ms at address in path")

    def failed(self, build, message, fault=None, key="SCRUM-59"):
        d = doc(build, statuses={key: "FAIL"}, fault=fault)
        for t in d["tests"]:
            if t["status"] == "FAIL":
                t["failure"] = message
        return d

    def test_a_failure_like_earlier_ones_names_their_builds_and_component(self):
        past = [self.failed(1, "No messages in kafka-messages-employee-events after 60 s", fault="es-pause:30"),
                self.failed(2, "No messages in kafka-messages-employee-events after 61 s", fault="es-pause:10"),
                self.failed(3, "Expected at least 2 employees but got 0")]
        result = triage.assess(self.failed(4, "No messages in kafka-messages-employee-events after 58 s"), past)
        f = result["failures"][0]
        self.assertTrue(f["seen_before"])
        self.assertEqual(f["builds"], ["1", "2"])
        self.assertEqual(f["likely_component"], "elasticsearch")
        new = triage.assess(self.failed(5, "Certificate verify failed: unknown CA"), past)["failures"][0]
        self.assertFalse(new["seen_before"])

    def test_new_and_surging_log_templates(self):
        def logged(build, counts):
            d = doc(build)
            d["build"]["log_templates"] = {"consumer": counts}
            return d
        history = [logged(b, {"Indexed <NUM> messages": 20, "Rejected <*>": 2}) for b in range(1, 6)]
        target = logged(6, {"Indexed <NUM> messages": 21, "Rejected <*>": 40, "Bulk write failed: <*>": 3})
        changes = triage.log_changes(target, history)
        self.assertEqual([n["template"] for n in changes["new"]], ["Bulk write failed: <*>"])
        self.assertEqual([s["template"] for s in changes["surging"]], ["Rejected <*>"])
        self.assertEqual(triage.log_changes(doc(7), history)["status"], "no logs")

    def test_purity(self):
        items = [{"component": "elasticsearch"}, {"component": "elasticsearch"}, {"component": "host"},
                 {"component": None}]
        self.assertEqual(triage.purity(items, [0, 0, 0, 1]), round(2 / 3, 3))


if __name__ == "__main__":
    unittest.main()
