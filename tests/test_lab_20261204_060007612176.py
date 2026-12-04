import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import whatsapp_delivery as delivery


class WhatsAppResponseShapeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        config = Path(temporary.name) / 'whatsapp.json'
        config.write_text(json.dumps({
            'enabled': True,
            'owner_jid': '12345678901@s.whatsapp.net',
        }), encoding='utf-8')
        self.client = delivery.WhatsApp(config=config)

    def scripted_transport(self, script):
        calls = []

        def urlopen(request, timeout):
            if isinstance(request, str):
                method, url = 'GET', request
            else:
                method, url = request.get_method(), request.full_url
            calls.append((method, url))
            index = len(calls) - 1
            self.assertLess(index, len(script), 'Unexpected transport call')
            expected_method, endpoint, payload = script[index]
            self.assertEqual((method, url),
                             (expected_method, delivery.BASE + endpoint))
            return io.BytesIO(json.dumps(payload).encode('utf-8'))

        return calls, urlopen

    def connected_health(self):
        return {'status': 'connected', 'session': delivery.SESSION}

    def test_non_object_health_is_retryable_without_post(self):
        for health in (None, [], True, 'connected'):
            with self.subTest(health=health):
                calls, fake = self.scripted_transport([
                    ('GET', '/health', health),
                ])
                with patch.object(delivery.urllib.request, 'urlopen', side_effect=fake):
                    with self.assertRaises(delivery.WhatsAppUnavailable):
                        self.client.send('hello', nonce='test-nonce')
                self.assertEqual(calls, [('GET', delivery.BASE + '/health')])

    def test_non_object_acknowledgement_requires_reconciliation(self):
        for acknowledgement in (None, [], True, 'sent'):
            with self.subTest(acknowledgement=acknowledgement):
                calls, fake = self.scripted_transport([
                    ('GET', '/health', self.connected_health()),
                    ('POST', '/send', acknowledgement),
                ])
                with patch.object(delivery.urllib.request, 'urlopen', side_effect=fake):
                    with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                        self.client.send('hello', nonce='test-nonce')
                self.assertEqual(calls, [
                    ('GET', delivery.BASE + '/health'),
                    ('POST', delivery.BASE + '/send'),
                ])

    def test_valid_acknowledgement_returns_message_id(self):
        calls, fake = self.scripted_transport([
            ('GET', '/health', self.connected_health()),
            ('POST', '/send', {'success': True, 'messageId': 'test-message-id'}),
        ])
        with patch.object(delivery.urllib.request, 'urlopen', side_effect=fake):
            result = self.client.send('hello', nonce='test-nonce')
        self.assertEqual(result, 'test-message-id')
        self.assertEqual(calls, [
            ('GET', delivery.BASE + '/health'),
            ('POST', delivery.BASE + '/send'),
        ])


if __name__ == '__main__':
    unittest.main()
