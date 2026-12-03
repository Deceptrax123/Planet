import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))

from whatsapp_delivery import SESSION, WhatsApp

spec = importlib.util.spec_from_file_location('reviewed_test_whatsapp', ROOT / 'tests' / 'test_whatsapp.py')
reviewed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reviewed)


class TimeoutConfidentialityRegression(unittest.TestCase):
    def test_timeout_exception_omits_private_response(self):
        import io

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / 'whatsapp.json'
            config.write_text(json.dumps({
                'enabled': True,
                'owner_jid': '919876543210@s.whatsapp.net',
            }))
            connected = io.BytesIO(json.dumps({
                'status': 'connected', 'session': SESSION,
            }).encode())
            with patch('whatsapp_delivery.urllib.request.urlopen',
                       side_effect=[connected, TimeoutError('private response')]):
                with self.assertRaisesRegex(RuntimeError, 'unconfirmed') as caught:
                    WhatsApp(config).send('Test', 'nonce')
            self.assertNotIn('private response', str(caught.exception))

    def test_existing_timeout_test_accepts_safe_exception(self):
        case = reviewed.WhatsAppDeliveryTests(
            'test_post_timeout_is_ambiguous_and_contains_no_credentials'
        )
        result = unittest.TestResult()
        case.run(result)
        self.assertTrue(result.wasSuccessful(),
                        f'Existing timeout test failed: {result.failures} {result.errors}')


if __name__ == '__main__':
    unittest.main()
