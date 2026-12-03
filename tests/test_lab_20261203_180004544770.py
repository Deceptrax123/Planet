import subprocess
import unittest
from unittest.mock import Mock, patch

from app.codex_rpc import CodexRPC


class HandshakeCleanupTests(unittest.TestCase):
    def setUp(self):
        self.process = Mock()
        self.process.poll.return_value = None
        self.selector = Mock()
        self.popen_patch = patch("app.codex_rpc.subprocess.Popen", return_value=self.process)
        self.selector_patch = patch("app.codex_rpc.selectors.DefaultSelector", return_value=self.selector)
        self.popen_patch.start()
        self.selector_patch.start()
        self.addCleanup(self.popen_patch.stop)
        self.addCleanup(self.selector_patch.stop)

    def assert_cleaned_up(self, terminated=True):
        self.selector.close.assert_called_once_with()
        self.process.stdin.close.assert_called_once_with()
        self.process.stdout.close.assert_called_once_with()
        if terminated:
            self.process.terminate.assert_called_once_with()
        else:
            self.process.terminate.assert_not_called()
        self.process.wait.assert_called_once_with(timeout=10)

    def test_initialize_failure_preserves_exception_and_cleans_up(self):
        sentinel = ValueError("initialize failed")
        with patch.object(CodexRPC, "call", side_effect=sentinel):
            with self.assertRaises(ValueError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, sentinel)
        self.assert_cleaned_up()

    def test_initialized_notification_failure_preserves_exception_and_cleans_up(self):
        sentinel = ValueError("initialized failed")
        with patch.object(CodexRPC, "call", return_value={}), patch.object(
            CodexRPC, "send", side_effect=sentinel
        ):
            with self.assertRaises(ValueError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, sentinel)
        self.assert_cleaned_up()

    def test_already_exited_child_is_reaped(self):
        self.process.poll.return_value = 1
        sentinel = ValueError("initialize failed")
        with patch.object(CodexRPC, "call", side_effect=sentinel):
            with self.assertRaises(ValueError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, sentinel)
        self.assert_cleaned_up(terminated=False)

    def test_wait_timeout_kills_and_reaps_child(self):
        self.process.wait.side_effect = [subprocess.TimeoutExpired("codex", 10), 0]
        sentinel = ValueError("initialize failed")
        with patch.object(CodexRPC, "call", side_effect=sentinel):
            with self.assertRaises(ValueError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, sentinel)
        self.selector.close.assert_called_once_with()
        self.process.stdin.close.assert_called_once_with()
        self.process.stdout.close.assert_called_once_with()
        self.process.terminate.assert_called_once_with()
        self.process.kill.assert_called_once_with()
        self.assertEqual(self.process.wait.call_count, 2)
        self.process.wait.assert_any_call(timeout=10)
        self.process.wait.assert_any_call()

    def test_cleanup_errors_do_not_replace_handshake_failure(self):
        sentinel = ValueError("initialize failed")
        self.selector.close.side_effect = OSError("selector close")
        self.process.stdin.close.side_effect = OSError("stdin close")
        self.process.stdout.close.side_effect = OSError("stdout close")
        self.process.terminate.side_effect = OSError("terminate")
        self.process.wait.side_effect = OSError("wait")
        with patch.object(CodexRPC, "call", side_effect=sentinel):
            with self.assertRaises(ValueError) as caught:
                CodexRPC()
        self.assertIs(caught.exception, sentinel)
        self.assert_cleaned_up()

    def test_successful_handshake_keeps_resources_open_until_close(self):
        with patch.object(CodexRPC, "call", return_value={}) as call, patch.object(
            CodexRPC, "send"
        ) as send:
            rpc = CodexRPC()
        call.assert_called_once_with(
            "initialize",
            {"clientInfo": {"name": "personal-assistant-monitor", "version": "1.0.0"},
             "capabilities": {"experimentalApi": True}},
        )
        send.assert_called_once_with({"method": "initialized", "params": {}})
        self.selector.close.assert_not_called()
        self.process.terminate.assert_not_called()
        rpc.close()
        self.assert_cleaned_up()


if __name__ == "__main__":
    unittest.main()
