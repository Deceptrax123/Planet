import io
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from app.codex_rpc import CodexRPC


class ConstructionCleanupTests(unittest.TestCase):
    def resources(self):
        process = Mock()
        process.stdin = io.BytesIO()
        process.stdout = io.BytesIO()
        process.wait.return_value = 0
        selector = Mock()
        return process, selector

    def construct(self, process, selector, stage=None, failure=None):
        factory = Mock(return_value=selector)
        if stage == 'factory':
            factory.side_effect = failure
        elif stage == 'register':
            selector.register.side_effect = failure
        elif stage == 'initialize':
            process.stdin.flush = Mock(side_effect=failure)
        elif stage == 'initialized':
            process.stdin.flush = Mock(side_effect=[None, failure])
        response = json.dumps({'id': 1, 'result': {}}).encode() + b'\n'
        selector.select.return_value = [(object(), 1)]
        with patch('app.codex_rpc.subprocess.Popen', return_value=process), \
             patch('app.codex_rpc.selectors.DefaultSelector', factory), \
             patch('app.codex_rpc.os.read', return_value=response):
            return CodexRPC()

    def test_each_construction_failure_cleans_up_and_preserves_exception(self):
        for stage in ('factory', 'register', 'initialize', 'initialized'):
            with self.subTest(stage=stage):
                process, selector = self.resources()
                failure = RuntimeError(stage)
                with self.assertRaises(RuntimeError) as caught:
                    self.construct(process, selector, stage, failure)
                self.assertIs(caught.exception, failure)
                self.assertTrue(process.stdin.closed)
                self.assertTrue(process.stdout.closed)
                process.terminate.assert_called_once_with()
                process.wait.assert_called_once_with(timeout=10)
                process.kill.assert_not_called()
                if stage == 'factory':
                    selector.close.assert_not_called()
                else:
                    selector.close.assert_called_once_with()

    def test_timeout_kills_and_second_wait_is_bounded(self):
        process, selector = self.resources()
        process.wait.side_effect = [
            subprocess.TimeoutExpired('fake', 10),
            subprocess.TimeoutExpired('fake', 10),
        ]
        failure = RuntimeError('handshake')
        with self.assertRaises(RuntimeError) as caught:
            self.construct(process, selector, 'initialize', failure)
        self.assertIs(caught.exception, failure)
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_count, 2)
        for call in process.wait.call_args_list:
            self.assertEqual(call.args, ())
            self.assertEqual(call.kwargs, {'timeout': 10})
        self.assertTrue(process.stdin.closed)
        self.assertTrue(process.stdout.closed)
        selector.close.assert_called_once_with()

    def test_cleanup_errors_do_not_stop_other_cleanup(self):
        process, selector = self.resources()
        process.stdin = Mock()
        process.stdout = Mock()
        process.stdin.close.side_effect = OSError('close')
        selector.close.side_effect = OSError('selector')
        process.terminate.side_effect = OSError('terminate')
        process.wait.side_effect = OSError('wait')
        process.kill.side_effect = OSError('kill')
        failure = RuntimeError('registration')
        with self.assertRaises(RuntimeError) as caught:
            self.construct(process, selector, 'register', failure)
        self.assertIs(caught.exception, failure)
        selector.close.assert_called_once_with()
        process.terminate.assert_called_once_with()
        process.kill.assert_called_once_with()
        self.assertEqual(process.wait.call_count, 2)
        for call in process.wait.call_args_list:
            self.assertEqual(call.kwargs, {'timeout': 10})
        process.stdin.close.assert_called_once_with()
        process.stdout.close.assert_called_once_with()

    def test_success_keeps_resources_usable(self):
        process, selector = self.resources()
        client = self.construct(process, selector)
        self.assertFalse(process.stdin.closed)
        self.assertFalse(process.stdout.closed)
        selector.close.assert_not_called()
        process.terminate.assert_not_called()
        process.wait.assert_not_called()
        client.send({'method': 'probe'})
        messages = [json.loads(line) for line in process.stdin.getvalue().splitlines()]
        self.assertEqual([m['method'] for m in messages],
                         ['initialize', 'initialized', 'probe'])
        self.assertEqual(messages[0]['id'], 1)
        self.assertEqual(client.notifications, [])
        selector.register.assert_called_once_with(process.stdout, 1)
        client.close()


if __name__ == '__main__':
    unittest.main()
