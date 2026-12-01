import subprocess
import unittest
from unittest.mock import MagicMock, call, patch

from app.codex_rpc import CodexRPC


class CodexRPCHandshakeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.process = MagicMock()
        self.selector = MagicMock()
        popen = patch('app.codex_rpc.subprocess.Popen', return_value=self.process)
        selector = patch('app.codex_rpc.selectors.DefaultSelector', return_value=self.selector)
        popen.start()
        selector.start()
        self.addCleanup(popen.stop)
        self.addCleanup(selector.stop)

    def test_initialize_failure_preserves_error_and_skips_notification(self):
        failure = RuntimeError('initialize failed')
        with patch.object(CodexRPC, 'call', side_effect=failure), \
             patch.object(CodexRPC, 'send') as send:
            with self.assertRaises(RuntimeError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        send.assert_not_called()
        self.selector.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_initialized_send_failure_preserves_error(self):
        failure = RuntimeError('notification failed')
        with patch.object(CodexRPC, 'call', return_value={}), \
             patch.object(CodexRPC, 'send', side_effect=failure) as send:
            with self.assertRaises(RuntimeError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        send.assert_called_once_with({'method': 'initialized', 'params': {}})
        self.selector.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_selector_close_failure_does_not_prevent_process_cleanup(self):
        failure = RuntimeError('initialize failed')
        self.selector.close.side_effect = RuntimeError('selector close failed')
        with patch.object(CodexRPC, 'call', side_effect=failure):
            with self.assertRaises(RuntimeError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_wait_timeout_escalates_to_kill_and_wait(self):
        failure = RuntimeError('initialize failed')
        self.process.wait.side_effect = [subprocess.TimeoutExpired('codex', 10), 0]
        with patch.object(CodexRPC, 'call', side_effect=failure):
            with self.assertRaises(RuntimeError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        self.process.kill.assert_called_once_with()
        self.assertEqual(self.process.wait.call_args_list, [call(timeout=10), call()])
        self.assertLess(self.process.method_calls.index(call.kill()),
                        self.process.method_calls.index(call.wait()))

    def test_successful_handshake_leaves_resources_open(self):
        with patch.object(CodexRPC, 'call', return_value={}), \
             patch.object(CodexRPC, 'send') as send:
            client = CodexRPC()
        send.assert_called_once_with({'method': 'initialized', 'params': {}})
        self.selector.close.assert_not_called()
        self.process.terminate.assert_not_called()
        self.process.wait.assert_not_called()
        client.close()


if __name__ == '__main__':
    unittest.main()
