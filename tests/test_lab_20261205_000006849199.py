"""Offline constructor cleanup regression; proposed, not executed."""
import io
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from app.codex_rpc import CodexRPC


class CodexRPCInitializationTests(unittest.TestCase):
    def setUp(self):
        self.process = Mock()
        self.process.stdin = io.BytesIO()
        self.process.stdout = Mock()
        self.process.wait.return_value = 0
        self.selector = Mock()
        self.popen = self.enterContext(
            patch('app.codex_rpc.subprocess.Popen', return_value=self.process)
        )
        self.factory = self.enterContext(
            patch('app.codex_rpc.selectors.DefaultSelector',
                  return_value=self.selector)
        )
        self.enterContext(patch('app.codex_rpc.os.read',
                                return_value=b'{"id": 1, "result": {}}\n'))
        self.selector.select.return_value = [(Mock(), 1)]

    def assert_reaped(self):
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_failure_at_each_acquisition_and_handshake_stage(self):
        for stage in ('selector', 'registration', 'initialize', 'initialized'):
            with self.subTest(stage=stage):
                error = RuntimeError(stage)
                self.factory.side_effect = None
                self.selector.register.side_effect = None
                self.selector.close.reset_mock()
                self.process.terminate.reset_mock()
                self.process.wait.reset_mock()
                self.process.stdin = io.BytesIO()
                if stage == 'selector':
                    self.factory.side_effect = error
                elif stage == 'registration':
                    self.selector.register.side_effect = error
                elif stage == 'initialize':
                    self.process.stdin = Mock()
                    self.process.stdin.write.side_effect = error
                else:
                    self.process.stdin = Mock()
                    self.process.stdin.write.side_effect = [None, error]
                with self.assertRaises(RuntimeError) as caught:
                    CodexRPC()
                self.assertIs(caught.exception, error)
                self.assert_reaped()
                if stage == 'selector':
                    self.selector.close.assert_not_called()
                else:
                    self.selector.close.assert_called_once_with()

    def test_cleanup_failures_preserve_original_error_and_attempt_reaping(self):
        original = ValueError('registration failed')
        self.selector.register.side_effect = original
        self.selector.close.side_effect = RuntimeError('selector close failed')
        self.process.terminate.side_effect = RuntimeError('terminate failed')
        self.process.wait.side_effect = [
            subprocess.TimeoutExpired('fake app-server', 10),
            RuntimeError('wait failed'),
        ]
        self.process.kill.side_effect = RuntimeError('kill failed')
        with self.assertRaises(ValueError) as caught:
            CodexRPC()
        self.assertIs(caught.exception, original)
        self.selector.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.kill.assert_called_once_with()
        self.assertEqual(self.process.wait.call_args_list,
                         [unittest.mock.call(timeout=10), unittest.mock.call()])

    def test_timeout_kills_then_reaps(self):
        original = RuntimeError('registration failed')
        self.selector.register.side_effect = original
        self.process.wait.side_effect = [
            subprocess.TimeoutExpired('fake app-server', 10), 0
        ]
        events = Mock()
        events.attach_mock(self.process.terminate, 'terminate')
        events.attach_mock(self.process.wait, 'wait')
        events.attach_mock(self.process.kill, 'kill')
        with self.assertRaises(RuntimeError) as caught:
            CodexRPC()
        self.assertIs(caught.exception, original)
        self.assertEqual(events.mock_calls, [
            unittest.mock.call.terminate(),
            unittest.mock.call.wait(timeout=10),
            unittest.mock.call.kill(),
            unittest.mock.call.wait(),
        ])

    def test_success_keeps_resources_open_and_preserves_handshake(self):
        client = CodexRPC()
        self.assertIs(client.process, self.process)
        self.assertIs(client.selector, self.selector)
        self.selector.close.assert_not_called()
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()
        self.process.wait.assert_not_called()
        self.assertEqual(
            [json.loads(line) for line in self.process.stdin.getvalue().splitlines()],
            [
                {'id': 1, 'method': 'initialize', 'params': {
                    'clientInfo': {'name': 'personal-assistant-monitor',
                                   'version': '1.0.0'},
                    'capabilities': {'experimentalApi': True},
                }},
                {'method': 'initialized', 'params': {}},
            ],
        )


if __name__ == '__main__':
    unittest.main()
