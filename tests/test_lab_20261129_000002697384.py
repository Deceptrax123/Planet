import subprocess
import unittest
from unittest.mock import Mock, patch

from app.codex_rpc import CodexRPC


class SetupCleanupTests(unittest.TestCase):
    def setUp(self):
        self.process = Mock()
        self.process.stdin = Mock()
        self.process.stdout = Mock()
        self.selector = Mock()
        self.popen = patch('app.codex_rpc.subprocess.Popen', return_value=self.process)
        self.selector_factory = patch('app.codex_rpc.selectors.DefaultSelector', return_value=self.selector)
        self.read = patch.object(CodexRPC, 'read', return_value={'id': 1, 'result': {}})
        self.popen.start()
        self.factory = self.selector_factory.start()
        self.read.start()
        self.addCleanup(self.popen.stop)
        self.addCleanup(self.selector_factory.stop)
        self.addCleanup(self.read.stop)

    def assert_process_cleaned(self):
        self.process.stdin.close.assert_called_once_with()
        self.process.stdout.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_setup_failures_preserve_exception_and_cleanup(self):
        for stage in ('selector', 'register', 'initialize', 'initialized'):
            with self.subTest(stage=stage):
                self.setUp_stage(stage)
                error = RuntimeError(stage)
                if stage == 'selector':
                    self.factory.side_effect = error
                elif stage == 'register':
                    self.selector.register.side_effect = error
                elif stage == 'initialize':
                    self.process.stdin.write.side_effect = error
                else:
                    self.process.stdin.write.side_effect = [None, error]
                with self.assertRaises(RuntimeError) as caught:
                    CodexRPC()
                self.assertIs(caught.exception, error)
                self.assert_process_cleaned()
                if stage != 'selector':
                    self.selector.close.assert_called_once_with()
                else:
                    self.selector.close.assert_not_called()

    def setUp_stage(self, stage):
        self.process.reset_mock()
        self.process.stdin.reset_mock()
        self.process.stdout.reset_mock()
        self.selector.reset_mock()
        self.factory.side_effect = None
        self.selector.register.side_effect = None
        self.process.stdin.write.side_effect = None

    def test_cleanup_failures_do_not_mask_setup_error_or_skip_cleanup(self):
        error = ValueError('registration')
        self.selector.register.side_effect = error
        self.selector.close.side_effect = OSError('selector close')
        self.process.stdin.close.side_effect = OSError('pipe close')
        self.process.terminate.side_effect = ProcessLookupError('already exited')
        with self.assertRaises(ValueError) as caught:
            CodexRPC()
        self.assertIs(caught.exception, error)
        self.assert_process_cleaned()
        self.selector.close.assert_called_once_with()

    def test_wait_timeout_kills_and_reaps(self):
        error = ValueError('registration')
        self.selector.register.side_effect = error
        self.process.wait.side_effect = [subprocess.TimeoutExpired('codex', 10), 0]
        with self.assertRaises(ValueError) as caught:
            CodexRPC()
        self.assertIs(caught.exception, error)
        self.process.kill.assert_called_once_with()
        self.assertEqual(self.process.wait.call_count, 2)
        self.process.wait.assert_any_call(timeout=10)
        self.process.wait.assert_any_call()
        self.process.stdin.close.assert_called_once_with()
        self.process.stdout.close.assert_called_once_with()

    def test_success_does_not_cleanup_during_setup(self):
        client = CodexRPC()
        self.selector.close.assert_not_called()
        self.process.stdin.close.assert_not_called()
        self.process.stdout.close.assert_not_called()
        self.process.terminate.assert_not_called()
        self.process.wait.assert_not_called()
        client.close()
        self.selector.close.assert_called_once_with()
        self.assert_process_cleaned()


if __name__ == '__main__':
    unittest.main()
