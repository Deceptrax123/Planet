"""Offline facade routing tests; production timeout behavior is unchanged.

Run: python -m unittest discover -s tests -p test_assistant_mcp_routing.py
The routing assertions reject both removal and universal use of timeout=130.
No tests have been executed as part of this proposal. Existing coverage was
not supplied, so check for duplicate coverage before adding this module.
"""
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


RESEARCH = {
    'research_status', 'research_probe', 'research_submit',
    'research_task', 'research_cancel', 'research_retry',
}
OTHER = {
    'notify_owner', 'memory_context', 'memory_record', 'memory_forget',
    'reminder_create', 'reminder_list', 'reminder_change',
    'activity_report', 'assistant_status', 'delivery_history',
}
FIXTURES = {
    'research_status': {},
    'research_probe': {'host': 'synthetic-host'},
    'research_submit': {
        'host': 'synthetic-host', 'project': '/synthetic/project',
        'prompt': 'Run repository unit tests', 'title': 'Synthetic test',
        'owner_request': 'Synthetic owner request to run repository tests',
        'idempotency_key': 'synthetic-routing-test',
    },
    'research_task': {'task_id': 'synthetic-task'},
    'research_cancel': {'task_id': 'synthetic-task'},
    'research_retry': {'task_id': 'synthetic-task'},
    'notify_owner': {
        'text': 'Synthetic update', 'event_key': 'synthetic-event',
        'source': 'https://example.com/source', 'reason': 'Synthetic fixture',
        'expires_at': '2030-01-01T12:00:00+00:00',
    },
    'memory_context': {'query': 'Synthetic topic'},
    'memory_record': {
        'topic': 'synthetic', 'text': 'Synthetic fact',
        'source': 'Synthetic direct statement',
    },
    'memory_forget': {
        'record_id': 'synthetic-record', 'source': 'Synthetic owner request',
    },
    'reminder_create': {
        'text': 'Synthetic reminder', 'due_at': '2030-01-01T12:00:00+00:00',
        'source': 'Synthetic owner request',
        'idempotency_key': 'synthetic-reminder',
    },
    'reminder_list': {},
    'reminder_change': {'reminder_id': 'synthetic-reminder', 'action': 'done'},
    'activity_report': {
        'agent': 'synthetic-agent', 'task_id': 'synthetic-task',
        'state': 'working', 'summary': 'Synthetic progress',
    },
    'assistant_status': {},
    'delivery_history': {'limit': 3},
}


class TimeoutRoutingTests(unittest.TestCase):
    def setUp(self):
        self.broker = Mock(return_value={'synthetic': 'result'})
        broker_module = types.ModuleType('assistant_broker')
        broker_module.request = self.broker
        source = Path(__file__).resolve().parents[1] / 'app' / 'assistant_mcp.py'
        spec = importlib.util.spec_from_file_location('routing_test_facade', source)
        self.facade = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {'assistant_broker': broker_module}):
            spec.loader.exec_module(self.facade)
        # Keep pause-state checks deterministic without reading runtime state.
        path_patch = patch.object(self.facade, 'Path')
        self.mock_path = path_patch.start()
        self.addCleanup(path_patch.stop)
        self.mock_path.return_value.exists.return_value = False

    def call(self, name, arguments):
        return self.facade.handle({
            'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments},
        })

    def test_explicit_fixtures_cover_every_advertised_tool(self):
        advertised = self.facade.handle({'method': 'tools/list'})['tools']
        names = [tool['name'] for tool in advertised]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), RESEARCH | OTHER)
        self.assertEqual(set(FIXTURES), RESEARCH | OTHER)
        self.assertFalse(RESEARCH & OTHER)

    def test_exact_forwarding_and_timeout_for_every_tool(self):
        for name, arguments in FIXTURES.items():
            with self.subTest(tool=name):
                self.broker.reset_mock()
                result = self.call(name, arguments)
                if name in RESEARCH:
                    self.broker.assert_called_once_with(name, arguments, timeout=130)
                else:
                    self.broker.assert_called_once_with(name, arguments)
                self.assertEqual(result, {
                    'content': [{'type': 'text', 'text': json.dumps({'synthetic': 'result'})}],
                })

    def test_unknown_tool_never_reaches_broker(self):
        with self.assertRaisesRegex(ValueError, 'Unknown tool'):
            self.call('synthetic_unknown_tool', {})
        self.broker.assert_not_called()

    def test_invalid_arguments_never_reach_broker(self):
        for name, arguments in FIXTURES.items():
            invalid_cases = [None, [], dict(arguments, unexpected_field=True)]
            for invalid in invalid_cases:
                with self.subTest(tool=name, arguments=invalid):
                    self.broker.reset_mock()
                    with self.assertRaises(ValueError):
                        self.call(name, invalid)
                    self.broker.assert_not_called()

    def test_missing_required_fields_never_reach_broker(self):
        for tool in self.facade.TOOLS:
            name = tool['name']
            for field in tool['inputSchema']['required']:
                with self.subTest(tool=name, missing=field):
                    arguments = dict(FIXTURES[name])
                    del arguments[field]
                    self.broker.reset_mock()
                    with self.assertRaises(ValueError):
                        self.call(name, arguments)
                    self.broker.assert_not_called()


if __name__ == '__main__':
    unittest.main()
