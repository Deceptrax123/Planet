from contextlib import contextmanager
import importlib.util
from pathlib import Path
import unittest


def load_target():
    path = Path(__file__).resolve().with_name('test_whatsapp.py')
    if not path.is_file():
        path = Path.cwd() / 'tests' / 'test_whatsapp.py'
    spec = importlib.util.spec_from_file_location('whatsapp_redaction_target', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TimeoutRedactionRegression(unittest.TestCase):
    def test_timeout_message_excludes_injected_detail(self):
        target = load_target()

        class CheckedDeliveryTests(target.WhatsAppDeliveryTests):
            @contextmanager
            def assertRaisesRegex(self, expected_exception, expected_regex, *args, **kwargs):
                with super().assertRaisesRegex(expected_exception, expected_regex, *args, **kwargs) as caught:
                    yield caught
                if expected_exception is RuntimeError and expected_regex == 'unconfirmed':
                    self.assertNotIn('private response', str(caught.exception))

        case = CheckedDeliveryTests(
            'test_post_timeout_is_ambiguous_and_contains_no_credentials'
        )
        result = unittest.TestResult()
        case.run(result)
        details = '\n'.join(trace for _, trace in result.errors + result.failures)
        self.assertTrue(result.wasSuccessful(), details)


if __name__ == '__main__':
    unittest.main()
