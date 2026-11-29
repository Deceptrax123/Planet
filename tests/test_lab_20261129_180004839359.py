"""Offline facade contract tests; no broker or network access.

Run: python -m unittest discover -s tests -p test_mcp_dispatch_contract.py
Expected: original passes; timeout-forwarding mutation fails.
Existing test coverage was not inspected and these tests were not run.
"""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch


FIXTURES = {
    'research_status': {},
    'research_probe': {'host': 'fixture-host'},
    'research_submit': {
        'host': 'fixture-host', 'project': '/fixture/project',
        'prompt': 'Run repository tests', 'title': 'Fixture task',
        'owner_request': 'Run repository tests',
        'idempotency_key': 'fixture-request', 'engine': 'codex',
    },
    'research_task': {'task_id': 'fixture-task', 'refresh': True},
    'research_cancel': {'task_id': 'fixture-task'},
    'research_retry': {'task_id': 'fixture-task'},
    'notify_owner': {
        'text': 'Fixture update', 'event_key': 'fixture-event',
        'source': 'https://example.org/fixture', 'reason': 'Fixture completed',
        'expires_at': '2030-01-01T12:00:00+00:00',
    },
    'memory_context': {'query': 'fixture', 'topics': ['routine'], 'limit': 1},
    'memory_record': {
        'topic': 'routine', 'text': 'Fixture fact', 'source': 'fixture',
        'confirmed': False, 'confidence': 0.5,
        'recurrence': {'weekdays': [0], 'start_local': '09:00'},
    },
    'memory_forget': {'record_id': 'fixture-record', 'source': 'fixture'},
    'reminder_create': {
        'text': 'Fixture reminder', 'due_at': '2030-01-01T12:00:00+00:00',
        'source': 'fixture', 'idempotency_key': 'fixture-reminder',
    },
    'reminder_list': {},
    'reminder_change': {'reminder_id': 'fixture-reminder', 'action': 'cancel'},
    'activity_report': {
        'agent': 'fixture-agent', 'task_id': 'fixture-task',
        'state': 'working', 'summary': 'Running fixture tests',
    },
    'assistant_status': {},
    'delivery_history': {'limit': 1},
}
RESEARCH_TOOLS = {
    'research_status', 'research_probe', 'research_submit',
    'research_task', 'research_cancel', 'research_retry',
}


def load_facade():
    # Stub the import before loading so real broker initialization cannot run.
    broker = types.ModuleType('assistant_broker')
    broker.request = Mock(side_effect=AssertionError('Unmocked broker call'))
    source = Path(__file__).resolve().parents[1] / 'app' / 'assistant_mcp.py'
    spec = importlib.util.spec_from_file_location('mcp_dispatch_fixture', source)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {'assistant_broker': broker}):
        spec.loader.exec_module(module)
    return module


class DispatchContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facade = load_facade()

    def setUp(self):
        self.request_patch = patch.object(self.facade, 'request')
        self.request = self.request_patch.start()
        self.addCleanup(self.request_patch.stop)
        self.request.return_value = {'ok': True, 'text': 'fixture'}
        # Replace Path entirely: no pause-file filesystem lookup is performed.
        self.path_patch = patch.object(self.facade, 'Path')
        self.path = self.path_patch.start()
        self.addCleanup(self.path_patch.stop)
        self.path.return_value.exists.return_value = False

    def call(self, name, arguments):
        return self.facade.handle({
            'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments},
        })

    def test_every_registered_tool_dispatches_once(self):
        names = [tool['name'] for tool in self.facade.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(FIXTURES))
        for name, fixture in FIXTURES.items():
            with self.subTest(tool=name):
                self.request.reset_mock()
                arguments = copy.deepcopy(fixture)
                before = copy.deepcopy(arguments)
                result = self.call(name, arguments)
                if name in RESEARCH_TOOLS:
                    self.request.assert_called_once_with(name, before, timeout=130)
                else:
                    self.request.assert_called_once_with(name, before)
                self.assertIs(self.request.call_args.args[1], arguments)
                self.assertEqual(arguments, before)
                self.assertNotIn('isError', result)
                self.assertEqual(result['content'][0]['type'], 'text')
                self.assertEqual(
                    json.loads(result['content'][0]['text']),
                    self.request.return_value,
                )

    def test_invalid_arguments_never_dispatch(self):
        cases = [
            ('research_probe', {}),
            ('research_probe', {'host': 1}),
            ('research_status', {'unexpected': True}),
            ('delivery_history', {'limit': True}),
            ('delivery_history', {'limit': 31}),
            ('reminder_change', {'reminder_id': 'fixture', 'action': 'invalid'}),
            ('memory_record', {
                'topic': 'routine', 'text': 'fixture', 'source': 'fixture',
                'recurrence': {'weekdays': [7]},
            }),
            ('memory_context', None),
            ('unknown_tool', {}),
        ]
        for name, arguments in cases:
            with self.subTest(tool=name, arguments=arguments):
                self.request.reset_mock()
                with self.assertRaises(ValueError):
                    self.call(name, arguments)
                self.request.assert_not_called()

    def test_paused_submit_never_dispatches(self):
        self.path.return_value.exists.return_value = True
        result = self.call('research_submit', copy.deepcopy(FIXTURES['research_submit']))
        self.request.assert_not_called()
        self.path.return_value.exists.assert_called_once_with()
        self.assertTrue(result['isError'])
        self.assertEqual(result['content'][0]['text'], 'New work is paused')

    def test_pause_does_not_block_status(self):
        self.path.return_value.exists.return_value = True
        result = self.call('research_status', {})
        self.request.assert_called_once_with('research_status', {}, timeout=130)
        self.assertNotIn('isError', result)

    def test_builtin_timeout_is_a_tool_error(self):
        self.request.side_effect = TimeoutError('fixture deadline exceeded')
        result = self.call('research_probe', copy.deepcopy(FIXTURES['research_probe']))
        self.request.assert_called_once_with(
            'research_probe', FIXTURES['research_probe'], timeout=130,
        )
        self.assertTrue(result['isError'])
        self.assertEqual(result['content'], [
            {'type': 'text', 'text': 'fixture deadline exceeded'},
        ])


if __name__ == '__main__':
    unittest.main()
