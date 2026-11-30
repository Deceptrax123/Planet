import io
import json
import unittest
from unittest.mock import patch

from app import whatsapp_delivery as delivery


class WhatsAppResponseShapeTests(unittest.TestCase):
    malformed_shapes = (None, [], 'unexpected', 42, 1.5, True, False)

    def setUp(self):
        config = {'enabled': True, 'owner_jid': '12345678901@s.whatsapp.net'}
        self.config_patch = patch.object(
            delivery.Path, 'read_text', return_value=json.dumps(config)
        )
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.client = delivery.WhatsApp()

    @staticmethod
    def response(value):
        return io.BytesIO(json.dumps(value).encode('utf-8'))

    @staticmethod
    def valid_health():
        return {'status': 'connected', 'session': delivery.SESSION}

    def assert_post_count(self, urlopen, expected):
        posts = [
            call.args[0]
            for call in urlopen.call_args_list
            if isinstance(call.args[0], delivery.urllib.request.Request)
            and call.args[0].get_method() == 'POST'
        ]
        self.assertEqual(len(posts), expected)
        for request in posts:
            self.assertEqual(request.full_url, delivery.BASE + '/send')

    def test_non_object_health_is_unavailable_before_any_post(self):
        for value in self.malformed_shapes:
            with self.subTest(value=value):
                with patch.object(
                    delivery.urllib.request, 'urlopen',
                    side_effect=[self.response(value)],
                ) as urlopen:
                    with self.assertRaisesRegex(
                        delivery.WhatsAppUnavailable, 'no send attempted'
                    ):
                        self.client.send('hello', 'test-nonce')
                    self.assertEqual(urlopen.call_count, 1)
                    self.assertEqual(urlopen.call_args.args[0], delivery.BASE + '/health')
                    self.assert_post_count(urlopen, 0)

    def test_non_object_acknowledgement_requires_reconciliation(self):
        for value in self.malformed_shapes:
            with self.subTest(value=value):
                with patch.object(
                    delivery.urllib.request, 'urlopen',
                    side_effect=[
                        self.response(self.valid_health()),
                        self.response(value),
                    ],
                ) as urlopen:
                    with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                        self.client.send('hello', 'test-nonce')
                    self.assertEqual(urlopen.call_count, 2)
                    self.assert_post_count(urlopen, 1)

    def test_valid_acknowledgement_returns_message_id(self):
        with patch.object(
            delivery.urllib.request, 'urlopen',
            side_effect=[
                self.response(self.valid_health()),
                self.response({'success': True, 'messageId': 'message-123'}),
            ],
        ) as urlopen:
            self.assertEqual(self.client.send('hello', 'test-nonce'), 'message-123')
            self.assertEqual(urlopen.call_count, 2)
            self.assert_post_count(urlopen, 1)


if __name__ == '__main__':
    unittest.main()
