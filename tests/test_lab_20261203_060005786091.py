import io
import json
import unittest
from unittest.mock import patch

from app import whatsapp_delivery as delivery


class WhatsAppJsonShapeTests(unittest.TestCase):
    malformed = (None, [], 'unexpected')
    config = {'enabled': True, 'owner_jid': '12345678901@s.whatsapp.net', 'mode': 'owner'}

    @staticmethod
    def response(value):
        return io.BytesIO(json.dumps(value).encode('utf-8'))

    def health(self):
        return {'status': 'connected', 'session': delivery.SESSION}

    def assert_health_request(self, call, timeout):
        self.assertEqual(call.args, (delivery.BASE + '/health',))
        self.assertEqual(call.kwargs, {'timeout': timeout})

    def assert_post_request(self, call):
        self.assertEqual(len(call.args), 1)
        request = call.args[0]
        self.assertEqual(request.full_url, delivery.BASE + '/send')
        self.assertEqual(request.get_method(), 'POST')
        self.assertEqual(call.kwargs, {'timeout': 45})
        self.assertEqual(json.loads(request.data), {
            'chatId': self.config['owner_jid'], 'message': 'hello'
        })

    def test_malformed_health_prevents_post(self):
        for value in self.malformed:
            with self.subTest(value=value):
                with patch.object(delivery.Path, 'read_text', return_value=json.dumps(self.config)), patch.object(delivery.urllib.request, 'urlopen', return_value=self.response(value)) as opener:
                    with self.assertRaisesRegex(delivery.WhatsAppUnavailable, 'no send attempted'):
                        delivery.WhatsApp().send('hello', 'nonce')
                    self.assertEqual(opener.call_count, 1)
                    self.assert_health_request(opener.call_args, 5)

    def test_malformed_acknowledgement_requires_reconciliation(self):
        for value in self.malformed:
            with self.subTest(value=value):
                with patch.object(delivery.Path, 'read_text', return_value=json.dumps(self.config)), patch.object(delivery.urllib.request, 'urlopen', side_effect=[self.response(self.health()), self.response(value)]) as opener:
                    with self.assertRaisesRegex(RuntimeError, 'reconcile before retry'):
                        delivery.WhatsApp().send('hello', 'nonce')
                    self.assertEqual(opener.call_count, 2)
                    self.assert_health_request(opener.call_args_list[0], 5)
                    self.assert_post_request(opener.call_args_list[1])

    def test_malformed_status_config_is_not_paired(self):
        for value in self.malformed:
            with self.subTest(value=value):
                with patch.object(delivery.Path, 'read_text', return_value=json.dumps(value)), patch.object(delivery.urllib.request, 'urlopen') as opener:
                    self.assertEqual(delivery.status(), {'state': 'not_paired'})
                    opener.assert_not_called()

    def test_malformed_status_health_is_disconnected(self):
        for value in self.malformed:
            with self.subTest(value=value):
                with patch.object(delivery.Path, 'read_text', return_value=json.dumps(self.config)), patch.object(delivery.urllib.request, 'urlopen', return_value=self.response(value)) as opener:
                    self.assertEqual(delivery.status(), {
                        'state': 'disconnected', 'mode': 'owner',
                        'scope': 'owner messages and forwards'
                    })
                    self.assertEqual(opener.call_count, 1)
                    self.assert_health_request(opener.call_args, 2)

    def test_malformed_send_config_prevents_all_requests(self):
        for value in self.malformed:
            with self.subTest(value=value):
                with patch.object(delivery.Path, 'read_text', return_value=json.dumps(value)), patch.object(delivery.urllib.request, 'urlopen') as opener:
                    with self.assertRaisesRegex(delivery.WhatsAppUnavailable, 'no send attempted'):
                        delivery.WhatsApp().send('hello', 'nonce')
                    opener.assert_not_called()

    def test_success_preserves_message_id(self):
        with patch.object(delivery.Path, 'read_text', return_value=json.dumps(self.config)), patch.object(delivery.urllib.request, 'urlopen', side_effect=[self.response(self.health()), self.response({'success': True, 'messageId': 'message-123'})]) as opener:
            self.assertEqual(delivery.WhatsApp().send('hello', 'nonce'), 'message-123')
            self.assertEqual(opener.call_count, 2)
            self.assert_health_request(opener.call_args_list[0], 5)
            self.assert_post_request(opener.call_args_list[1])

    def test_wrong_session_prevents_post(self):
        with patch.object(delivery.Path, 'read_text', return_value=json.dumps(self.config)), patch.object(delivery.urllib.request, 'urlopen', return_value=self.response({'status': 'connected', 'session': 'different-session'})) as opener:
            with self.assertRaises(delivery.WhatsAppUnavailable):
                delivery.WhatsApp().send('hello', 'nonce')
            self.assertEqual(opener.call_count, 1)
            self.assert_health_request(opener.call_args, 5)


if __name__ == '__main__':
    unittest.main()
