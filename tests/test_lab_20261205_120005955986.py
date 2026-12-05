import io
import json
import unittest
import urllib.error
from unittest.mock import MagicMock, Mock, patch

from app import whatsapp_delivery as delivery


def response(payload):
    context = MagicMock()
    context.__enter__.return_value = io.StringIO(json.dumps(payload))
    return context


class WhatsAppResponseShapeTests(unittest.TestCase):
    def setUp(self):
        self.config = Mock()
        self.config.read_text.return_value = json.dumps({
            'enabled': True,
            'owner_jid': '12345678901@s.whatsapp.net',
            'mode': 'owner',
        })
        self.client = delivery.WhatsApp()
        self.client.config = self.config
        self.health = {'status': 'connected', 'session': delivery.SESSION}

    def assert_post_count(self, opener, expected):
        posts = [
            call for call in opener.call_args_list
            if isinstance(call.args[0], delivery.urllib.request.Request)
            and call.args[0].get_method() == 'POST'
        ]
        self.assertEqual(len(posts), expected)

    def test_malformed_health_prevents_send(self):
        for payload in (None, [], 'connected'):
            with self.subTest(payload=payload):
                with patch.object(delivery.urllib.request, 'urlopen',
                                  return_value=response(payload)) as opener:
                    with self.assertRaises(delivery.WhatsAppUnavailable):
                        self.client.send('hello', 'nonce')
                    self.assertEqual(opener.call_count, 1)
                    self.assertEqual(opener.call_args.args[0], delivery.BASE + '/health')
                    self.assert_post_count(opener, 0)

    def test_malformed_health_status_is_disconnected(self):
        for payload in (None, [], 'connected'):
            with self.subTest(payload=payload):
                with patch.object(delivery, 'CONFIG', self.config):
                    with patch.object(delivery.urllib.request, 'urlopen',
                                      return_value=response(payload)) as opener:
                        self.assertEqual(delivery.status()['state'], 'disconnected')
                        self.assertEqual(opener.call_count, 1)
                        self.assert_post_count(opener, 0)

    def test_malformed_acknowledgement_requires_reconciliation(self):
        for payload in (None, [], 'sent'):
            with self.subTest(payload=payload):
                with patch.object(delivery.urllib.request, 'urlopen',
                                  side_effect=[response(self.health), response(payload)]) as opener:
                    with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                        self.client.send('hello', 'nonce')
                    self.assertEqual(opener.call_count, 2)
                    self.assert_post_count(opener, 1)

    def test_valid_acknowledgement_returns_message_id(self):
        with patch.object(delivery.urllib.request, 'urlopen', side_effect=[
            response(self.health),
            response({'success': True, 'messageId': 'message-1'}),
        ]) as opener:
            self.assertEqual(self.client.send('hello', 'nonce'), 'message-1')
            self.assertEqual(opener.call_count, 2)
            self.assert_post_count(opener, 1)

    def test_post_urlerror_requires_reconciliation_without_retry(self):
        with patch.object(delivery.urllib.request, 'urlopen', side_effect=[
            response(self.health),
            urllib.error.URLError('connection lost'),
        ]) as opener:
            with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                self.client.send('hello', 'nonce')
            self.assertEqual(opener.call_count, 2)
            self.assert_post_count(opener, 1)


if __name__ == '__main__':
    unittest.main()
