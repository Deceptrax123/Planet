import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app import whatsapp_delivery as delivery


class WhatsAppResponseShapeTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        config = Path(self.directory.name) / 'whatsapp.json'
        config.write_text(json.dumps({
            'enabled': True,
            'owner_jid': '12345678901@s.whatsapp.net',
        }))
        self.client = delivery.WhatsApp(config)

    @staticmethod
    def response(value):
        return io.StringIO(json.dumps(value))

    @staticmethod
    def post_count(open_mock):
        return sum(
            isinstance(call.args[0], delivery.urllib.request.Request)
            and call.args[0].get_method() == 'POST'
            for call in open_mock.call_args_list
        )

    def test_malformed_health_prevents_post(self):
        for payload in (None, [], 'connected'):
            with self.subTest(payload=payload):
                with patch.object(
                    delivery.urllib.request, 'urlopen',
                    side_effect=[self.response(payload)],
                ) as opened:
                    with self.assertRaises(delivery.WhatsAppUnavailable):
                        self.client.send('test message', 'test-nonce')
                self.assertEqual(opened.call_count, 1)
                self.assertEqual(opened.call_args.args[0], delivery.BASE + '/health')
                self.assertEqual(self.post_count(opened), 0)

    def test_malformed_acknowledgement_requires_reconciliation(self):
        for payload in (None, [], 'sent'):
            with self.subTest(payload=payload):
                with patch.object(
                    delivery.urllib.request, 'urlopen',
                    side_effect=[
                        self.response({'status': 'connected', 'session': delivery.SESSION}),
                        self.response(payload),
                    ],
                ) as opened:
                    with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                        self.client.send('test message', 'test-nonce')
                self.assertEqual(opened.call_count, 2)
                self.assertEqual(self.post_count(opened), 1)

    def test_valid_acknowledgement_returns_message_id(self):
        with patch.object(
            delivery.urllib.request, 'urlopen',
            side_effect=[
                self.response({'status': 'connected', 'session': delivery.SESSION}),
                self.response({'success': True, 'messageId': 'test-message-id'}),
            ],
        ) as opened:
            result = self.client.send('test message', 'test-nonce')
        self.assertEqual(result, 'test-message-id')
        self.assertEqual(opened.call_count, 2)
        self.assertEqual(self.post_count(opened), 1)
        request = opened.call_args.args[0]
        self.assertEqual(request.full_url, delivery.BASE + '/send')
        self.assertEqual(json.loads(request.data), {
            'chatId': '12345678901@s.whatsapp.net',
            'message': 'test message',
        })


if __name__ == '__main__':
    unittest.main()
