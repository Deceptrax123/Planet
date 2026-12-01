import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from app import whatsapp_delivery as delivery


class WhatsAppResponseShapeTests(unittest.TestCase):
    def setUp(self):
        self.config_patch = patch.object(
            Path,
            'read_text',
            return_value=json.dumps({
                'enabled': True,
                'owner_jid': '12345678901@s.whatsapp.net',
            }),
        )
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.client = delivery.WhatsApp(config='unused.json')

    def response(self, value):
        return io.StringIO(json.dumps(value))

    def healthy_response(self):
        return self.response({
            'status': 'connected',
            'session': delivery.SESSION,
        })

    def posts(self, opener):
        return [
            call.args[0]
            for call in opener.call_args_list
            if isinstance(call.args[0], delivery.urllib.request.Request)
            and call.args[0].get_method() == 'POST'
        ]

    def test_non_object_health_prevents_post(self):
        for value in (None, [], 'connected'):
            with self.subTest(value=value):
                with patch.object(
                    delivery.urllib.request,
                    'urlopen',
                    return_value=self.response(value),
                ) as opener:
                    with self.assertRaises(delivery.WhatsAppUnavailable):
                        self.client.send('hello', nonce='test')
                    self.assertEqual(opener.call_count, 1)
                    self.assertEqual(opener.call_args.args[0], delivery.BASE + '/health')
                    self.assertEqual(self.posts(opener), [])

    def test_non_object_acknowledgement_requires_reconciliation(self):
        for value in (None, [], 'sent'):
            with self.subTest(value=value):
                with patch.object(
                    delivery.urllib.request,
                    'urlopen',
                    side_effect=[self.healthy_response(), self.response(value)],
                ) as opener:
                    with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                        self.client.send('hello', nonce='test')
                    self.assertEqual(opener.call_count, 2)
                    posts = self.posts(opener)
                    self.assertEqual(len(posts), 1)
                    self.assertEqual(posts[0].full_url, delivery.BASE + '/send')

    def test_valid_acknowledgement_returns_message_id(self):
        with patch.object(
            delivery.urllib.request,
            'urlopen',
            side_effect=[
                self.healthy_response(),
                self.response({'success': True, 'messageId': 'message-123'}),
            ],
        ) as opener:
            self.assertEqual(self.client.send('hello', nonce='test'), 'message-123')
            self.assertEqual(opener.call_count, 2)
            posts = self.posts(opener)
            self.assertEqual(len(posts), 1)
            self.assertEqual(json.loads(posts[0].data), {
                'chatId': '12345678901@s.whatsapp.net',
                'message': 'hello',
            })


if __name__ == '__main__':
    unittest.main()
