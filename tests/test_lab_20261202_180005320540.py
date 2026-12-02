import json
import subprocess
import unittest
from unittest.mock import Mock, call, patch

from app.codex_rpc import CodexRPC


class StartupFailure(Exception):
    pass


class CodexRPCStartupTests(unittest.TestCase):
    def setUp(self):
        self.process = Mock()
        self.selector = Mock()
        self.popen = self.enterContext(
            patch('app.codex_rpc.subprocess.Popen', return_value=self.process)
        )
        self.selector_factory = self.enterContext(
            patch('app.codex_rpc.selectors.DefaultSelector',
                  return_value=self.selector)
        )
        self.read = self.enterContext(
            patch.object(CodexRPC, 'read', return_value={'id': 1, 'result': {}})
        )

    def assert_startup_failure(self, failure):
        with self.assertRaises(StartupFailure) as caught:
            CodexRPC()
        self.assertIs(caught.exception, failure)

    def assert_process_cleaned(self):
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)
        self.process.kill.assert_not_called()

    def test_selector_creation_failure_cleans_process(self):
        failure = StartupFailure('selector creation')
        self.selector_factory.side_effect = failure
        self.assert_startup_failure(failure)
        self.selector.close.assert_not_called()
        self.assert_process_cleaned()

    def test_registration_failure_closes_acquired_selector(self):
        failure = StartupFailure('registration')
        self.selector.register.side_effect = failure
        self.assert_startup_failure(failure)
        self.selector.close.assert_called_once_with()
        self.assert_process_cleaned()

    def test_initialize_failure_cleans_resources(self):
        failure = StartupFailure('initialize')
        self.read.side_effect = failure
        self.assert_startup_failure(failure)
        self.selector.close.assert_called_once_with()
        self.assert_process_cleaned()

    def test_initialized_send_failure_cleans_resources(self):
        failure = StartupFailure('initialized send')
        self.process.stdin.write.side_effect = [None, failure]
        self.assert_startup_failure(failure)
        self.assertEqual(self.process.stdin.write.call_count, 2)
        self.selector.close.assert_called_once_with()
        self.assert_process_cleaned()

    def test_cleanup_failures_preserve_startup_exception(self):
        for operation in ('selector_close', 'terminate', 'wait'):
            with self.subTest(operation=operation):
                self.process.reset_mock(side_effect=True)
                self.selector.reset_mock(side_effect=True)
                failure = StartupFailure('initialize')
                self.read.side_effect = failure
                cleanup_failure = OSError('cleanup')
                if operation == 'selector_close':
                    self.selector.close.side_effect = cleanup_failure
                elif operation == 'terminate':
                    self.process.terminate.side_effect = cleanup_failure
                else:
                    self.process.wait.side_effect = cleanup_failure
                self.assert_startup_failure(failure)
                self.selector.close.assert_called_once_with()
                self.process.terminate.assert_called_once_with()
                self.process.wait.assert_called_once_with(timeout=10)

    def test_wait_timeout_kills_then_waits(self):
        failure = StartupFailure('initialize')
        self.read.side_effect = failure
        self.process.wait.side_effect = [
            subprocess.TimeoutExpired('fake-codex', 10), None
        ]
        self.assert_startup_failure(failure)
        self.assertEqual(self.process.method_calls, [
            call.terminate(), call.wait(timeout=10), call.kill(), call.wait()
        ])

    def test_kill_failure_still_attempts_final_wait(self):
        failure = StartupFailure('initialize')
        self.read.side_effect = failure
        self.process.wait.side_effect = [
            subprocess.TimeoutExpired('fake-codex', 10), None
        ]
        self.process.kill.side_effect = OSError('kill failed')
        self.assert_startup_failure(failure)
        self.assertEqual(self.process.method_calls, [
            call.terminate(), call.wait(timeout=10), call.kill(), call.wait()
        ])

    def test_successful_startup_does_not_clean_up(self):
        client = CodexRPC()
        self.assertIs(client.process, self.process)
        self.assertIs(client.selector, self.selector)
        self.selector.register.assert_called_once()
        messages = [
            json.loads(args.args[0])
            for args in self.process.stdin.write.call_args_list
        ]
        self.assertEqual(messages[0]['method'], 'initialize')
        self.assertEqual(messages[1], {'method': 'initialized', 'params': {}})
        self.selector.close.assert_not_called()
        self.process.terminate.assert_not_called()
        self.process.wait.assert_not_called()
        self.process.kill.assert_not_called()

    def test_popen_failure_does_not_acquire_selector(self):
        failure = StartupFailure('spawn')
        self.popen.side_effect = failure
        self.assert_startup_failure(failure)
        self.selector_factory.assert_not_called()
        self.process.terminate.assert_not_called()


if __name__ == '__main__':
    unittest.main()
