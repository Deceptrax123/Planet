"""Offline handshake cleanup regressions. No subprocess or network is used."""
import json
import subprocess
import unittest
from unittest.mock import Mock, patch

from app.codex_rpc import CodexRPC


class HandshakeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.process = Mock()
        self.selector = Mock()
        self.popen_patch = patch(
            'app.codex_rpc.subprocess.Popen', return_value=self.process
        )
        self.selector_patch = patch(
            'app.codex_rpc.selectors.DefaultSelector',
            return_value=self.selector,
        )
        self.popen_patch.start()
        self.addCleanup(self.popen_patch.stop)
        self.selector_patch.start()
        self.addCleanup(self.selector_patch.stop)

    def assert_cleaned(self):
        self.selector.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_initialize_timeout_preserves_exception(self):
        failure = TimeoutError('injected timeout')
        with patch.object(CodexRPC, 'read', side_effect=failure):
            with self.assertRaises(TimeoutError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        self.assert_cleaned()

    def test_initialize_rpc_error_cleans_up(self):
        error = {'code': -32000, 'message': 'injected RPC error'}
        with patch.object(CodexRPC, 'read', return_value={
            'id': 1, 'error': error,
        }):
            with self.assertRaises(RuntimeError) as caught:
                CodexRPC()
        self.assertEqual(str(caught.exception), json.dumps(error))
        self.assert_cleaned()

    def test_initialized_send_failure_preserves_exception(self):
        failure = BrokenPipeError('injected initialized failure')
        self.process.stdin.flush.side_effect = [None, failure]
        with patch.object(CodexRPC, 'read', return_value={
            'id': 1, 'result': {},
        }):
            with self.assertRaises(BrokenPipeError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        sent = [json.loads(call.args[0])
                for call in self.process.stdin.write.call_args_list]
        self.assertEqual([message['method'] for message in sent],
                         ['initialize', 'initialized'])
        self.assert_cleaned()

    def test_selector_failure_still_attempts_process_cleanup(self):
        failure = TimeoutError('original handshake failure')
        self.selector.close.side_effect = OSError('selector cleanup failure')
        with patch.object(CodexRPC, 'read', side_effect=failure):
            with self.assertRaises(TimeoutError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        self.assert_cleaned()

    def test_process_cleanup_failure_preserves_handshake_exception(self):
        failure = TimeoutError('original handshake failure')
        self.process.terminate.side_effect = OSError('terminate failure')
        with patch.object(CodexRPC, 'read', side_effect=failure):
            with self.assertRaises(TimeoutError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        self.selector.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()

    def test_cleanup_escalates_after_wait_timeout(self):
        failure = TimeoutError('original handshake failure')
        self.process.wait.side_effect = [
            subprocess.TimeoutExpired('fake-codex', 10), 0,
        ]
        with patch.object(CodexRPC, 'read', side_effect=failure):
            with self.assertRaises(TimeoutError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, failure)
        self.selector.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.kill.assert_called_once_with()
        self.assertEqual(self.process.wait.call_count, 2)
        self.assertEqual(self.process.wait.call_args_list[0].kwargs,
                         {'timeout': 10})
        self.assertEqual(self.process.wait.call_args_list[1].args, ())
        self.assertEqual(self.process.wait.call_args_list[1].kwargs, {})

    def test_success_leaves_resources_open(self):
        with patch.object(CodexRPC, 'read', return_value={
            'id': 1, 'result': {},
        }):
            client = CodexRPC()
        self.assertIs(client.process, self.process)
        sent = [json.loads(call.args[0])
                for call in self.process.stdin.write.call_args_list]
        self.assertEqual([message['method'] for message in sent],
                         ['initialize', 'initialized'])
        self.selector.close.assert_not_called()
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()
        self.process.wait.assert_not_called()


if __name__ == '__main__':
    unittest.main()
