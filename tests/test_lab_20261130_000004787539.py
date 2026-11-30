import importlib.util
from pathlib import Path
import unittest


SOURCE = Path(__file__).resolve().parent / "test_assistant.py"
spec = importlib.util.spec_from_file_location("assistant_tests_under_review", SOURCE)
assistant_tests = importlib.util.module_from_spec(spec)
spec.loader.exec_module(assistant_tests)


class CountingSender:
    def __init__(self, sender):
        self.delegate = sender.send
        self.calls = []

    @property
    def send(self):
        return self.invoke

    @send.setter
    def send(self, callback):
        self.delegate = callback

    def invoke(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.delegate(*args, **kwargs)


class AmbiguousFailureRegression(unittest.TestCase):
    def test_existing_scenario_invokes_transport_once(self):
        case = assistant_tests.ReminderTests(
            "test_ambiguous_transport_failure_is_not_blindly_retried"
        )
        case.setUp()
        self.addCleanup(case.tearDown)
        sender = CountingSender(case.scheduler.sender)
        case.scheduler.sender = sender

        case.test_ambiguous_transport_failure_is_not_blindly_retried()

        self.assertEqual(len(sender.calls), 1)


if __name__ == "__main__":
    unittest.main()
