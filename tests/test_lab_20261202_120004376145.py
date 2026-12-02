"""Offline regression: passes original source; rejects the 59-second control.

No execution has been performed. Exact-deadline eligibility is not asserted.
"""
from datetime import timedelta
import importlib.util
from pathlib import Path
import unittest


class RetryDelayRegression(unittest.TestCase):
    def test_existing_rate_limit_scenario_does_not_send_at_59_seconds(self):
        source = Path(__file__).resolve().parent / "tests" / "test_assistant.py"
        spec = importlib.util.spec_from_file_location("assistant_retry_subject", source)
        subject = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(subject)

        case = subject.ReminderTests("test_rate_limit_is_retried")
        case.setUp()
        self.addCleanup(case.tearDown)
        original_tick = case.scheduler.tick
        probes = []

        def tick_with_boundary_probe(now):
            result = original_tick(now)
            if now == case.when + timedelta(seconds=30):
                original_tick(case.when + timedelta(seconds=59))
                probes.append(59)
                self.assertEqual(
                    case.sent, [],
                    "RetryLater(60) must prevent delivery at +59 seconds",
                )
            return result

        case.scheduler.tick = tick_with_boundary_probe
        case.test_rate_limit_is_retried()
        self.assertEqual(probes, [59])
        self.assertEqual(len(case.sent), 1)


if __name__ == "__main__":
    unittest.main()
