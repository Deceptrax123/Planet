from contextlib import contextmanager
import importlib.util
from pathlib import Path
import unittest


class TimeoutMessageRegression(unittest.TestCase):
    def test_timeout_outer_message_omits_private_detail(self):
        source = Path(__file__).resolve().parent / 'tests' / 'test_whatsapp.py'
        if not source.is_file():
            source = Path(__file__).resolve().parent / 'test_whatsapp.py'
        spec = importlib.util.spec_from_file_location('whatsapp_timeout_subject', source)
        subject = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(subject)
        observed = []

        class CheckedDeliveryTests(subject.WhatsAppDeliveryTests):
            @contextmanager
            def assertRaisesRegex(self, expected_exception, expected_regex, *args, **kwargs):
                with super().assertRaisesRegex(expected_exception, expected_regex, *args, **kwargs) as caught:
                    yield caught
                observed.append(str(caught.exception))

        case = CheckedDeliveryTests('test_post_timeout_is_ambiguous_and_contains_no_credentials')
        result = unittest.TestResult()
        case.run(result)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
        self.assertEqual(len(observed), 1)
        self.assertIn('unconfirmed', observed[0])
        self.assertNotIn('private response', observed[0])
        self.assertNotIn('PRIVATE_DETAIL_SENTINEL', observed[0])


if __name__ == '__main__':
    unittest.main()
