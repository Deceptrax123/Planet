"""Offline facade tests. Run with python -m unittest discover -s tests.

Existing test coverage was not supplied and has not been checked.
No tests were executed during this review. These tests measure dispatch,
not remote reliability or timeout adequacy. Live defaults remain unchanged.
"""
import copy
import importlib.util
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, call, patch


SOURCE = Path(__file__).resolve().parents[1] / 'app' / 'assistant_mcp.py'
RESEARCH = {
    'research_status', 'research_probe', 'research_submit',
    'research_task', 'research_cancel', 'research_retry',
}
FIXTURES = {
    'research_status': {},
    'research_probe': {'host': 'synthetic-host'},
    'research_submit': {
        'host': 'synthetic-host', 'project': '/synthetic/project',
        'prompt': 'Inspect synthetic fixtures', 'title': 'Fixture task',
        'owner_request': 'Synthetic test request',
        'idempotency_key': 'fixture-submit', 'parent_id': 'fixture-parent',
        'engine': 'codex', 'model': 'gpt-6-luna',
        'notify_completion': False, 'timeout_minutes': 7,
    },
    'research_task': {'task_id': 'fixture-task', 'refresh': False},
    'research_cancel': {'task_id': 'fixture-task'},
    'research_retry': {'task_id': 'fixture-task'},
    'notify_owner': {
        'text': 'Synthetic update', 'event_key': 'fixture-event',
        'source': 'https://example.invalid/fixture', 'reason': 'Fixture',
        'expires_at': '2030-01-01T12:00:00+00:00', 'kind': 'update',
        'image_url': 'https://example.invalid/image.png',
        'delivery_channel': 'discord', 'priority': 'important',
    },
    'memory_context': {
        'query': 'Synthetic topic', 'topics': ['fixture'],
        'at': '2030-01-01T00:00:00+00:00',
        'include_candidates': False, 'limit': 3,
    },
    'memory_record': {
        'topic': 'fixture', 'text': 'Synthetic fact', 'source': 'fixture',
        'confirmed': False, 'confidence': 0.5, 'tags': ['synthetic'],
        'recurrence': {'weekdays': [0, 6], 'start_local': '09:00',
                       'end_local': '10:00'},
    },
    'memory_forget': {'record_id': 'fixture-record', 'source': 'fixture'},
    'reminder_create': {
        'text': 'Synthetic reminder', 'due_at': '2030-01-01T12:00:00+00:00',
        'source': 'fixture', 'idempotency_key': 'fixture-reminder',
        'timezone_name': 'UTC', 'repeat': 'none',
        'delivery_channel': 'discord', 'allow_quiet': False,
    },
    'reminder_list': {},
    'reminder_change': {
        'reminder_id': 'fixture-reminder', 'action': 'snooze',
        'due_at': '2030-01-02T12:00:00+00:00',
    },
    'activity_report': {
        'agent': 'synthetic', 'task_id': 'fixture-task', 'summary': 'Fixture',
        'model': 'fixture-model', 'parent_id': 'fixture-parent',
        'state': 'working',
    },
    'assistant_status': {},
    'delivery_history': {'limit': 3},
}
SENTINEL = {'fixture': ['Unicode: café', 7, False, None]}


def load_facade(source):
    broker = types.ModuleType('assistant_broker')
    broker.request = Mock(return_value=copy.deepcopy(SENTINEL))
    spec = importlib.util.spec_from_file_location('_offline_facade', SOURCE)
    module = importlib.util.module_from_spec(spec)
    # Restore any existing broker import, including its absence.
    with patch.dict(sys.modules, {'assistant_broker': broker}):
        exec(compile(source, str(SOURCE), 'exec'), module.__dict__)
    return module, broker.request


def invoke(module, name, arguments):
    # Never consult the real pause file; restore Path.exists after each call.
    with patch.object(module.Path, 'exists', return_value=False):
        return module.handle({
            'method': 'tools/call',
            'params': {'name': name, 'arguments': arguments},
        })


class DispatchRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = SOURCE.read_text(encoding='utf-8')

    def setUp(self):
        self.module, self.broker = load_facade(self.source)

    def assert_dispatch(self, module, broker, name):
        broker.reset_mock()
        arguments = copy.deepcopy(FIXTURES[name])
        expected = copy.deepcopy(arguments)
        # Snapshot at invocation, so later mutation cannot conceal bad forwarding.
        captured = []
        def reply(*args, **kwargs):
            captured.append((copy.deepcopy(args), copy.deepcopy(kwargs)))
            return copy.deepcopy(SENTINEL)
        broker.side_effect = reply
        result = invoke(module, name, arguments)
        keywords = {'timeout': 130} if name in RESEARCH else {}
        self.assertEqual(broker.call_args_list, [call(name, expected, **keywords)])
        self.assertEqual(captured, [((name, expected), keywords)])
        self.assertEqual(arguments, expected)
        self.assertEqual(set(result), {'content'})
        self.assertEqual(len(result['content']), 1)
        self.assertEqual(result['content'][0]['type'], 'text')
        self.assertEqual(json.loads(result['content'][0]['text']), SENTINEL)

    def assert_rejected(self, module, broker, name, arguments):
        broker.reset_mock()
        with self.assertRaises(ValueError):
            invoke(module, name, arguments)
        broker.assert_not_called()

    def test_catalog_and_every_tool_dispatch(self):
        names = [spec['name'] for spec in self.module.TOOLS]
        self.assertEqual(len(names), len(set(names)))
        self.assertEqual(set(names), set(FIXTURES))
        self.assertEqual({name for name in names if name.startswith('research_')},
                         RESEARCH)
        for name in FIXTURES:
            with self.subTest(tool=name):
                self.assert_dispatch(self.module, self.broker, name)

    def test_unknown_fields_and_missing_required_fields(self):
        for spec in self.module.TOOLS:
            name = spec['name']
            with self.subTest(tool=name, invalid='unknown field'):
                args = copy.deepcopy(FIXTURES[name])
                args['unexpected_fixture_field'] = True
                self.assert_rejected(self.module, self.broker, name, args)
            for required in spec['inputSchema']['required']:
                with self.subTest(tool=name, missing=required):
                    args = copy.deepcopy(FIXTURES[name])
                    del args[required]
                    self.assert_rejected(self.module, self.broker, name, args)

    def test_invalid_values_never_reach_broker(self):
        cases = [
            ('delivery_history', {'limit': True}),
            ('delivery_history', {'limit': 0}),
            ('delivery_history', {'limit': 31}),
            ('memory_context', {'query': 7}),
            ('memory_context', {'query': 'fixture', 'topics': [7]}),
            ('memory_context', {'query': 'fixture', 'include_candidates': 1}),
            ('reminder_change', {'reminder_id': 'fixture', 'action': 'invalid'}),
            ('memory_record', dict(FIXTURES['memory_record'], confidence=float('nan'))),
            ('memory_record', dict(FIXTURES['memory_record'], confidence=float('inf'))),
            ('memory_record', dict(FIXTURES['memory_record'], recurrence={'weekdays': [7]})),
            ('memory_record', dict(FIXTURES['memory_record'], recurrence={'unknown': 1})),
            ('assistant_status', None),
            ('assistant_status', []),
            ('unknown_fixture_tool', {}),
        ]
        for name, arguments in cases:
            with self.subTest(tool=name, arguments=arguments):
                self.assert_rejected(self.module, self.broker, name, arguments)

    def test_independent_failed_controls(self):
        # Each mutation starts from the supplied source independently.
        controls = [
            ('timeout=130', 'timeout=129', 'research_probe'),
            ('else request(name, arguments)', 'else request(name, {})',
             'memory_context'),
            ('_validate_schema(arguments, spec["inputSchema"])', 'pass', None),
        ]
        for old, new, name in controls:
            with self.subTest(mutation=new):
                self.assertEqual(self.source.count(old), 1,
                                 'Control anchor must occur exactly once')
                module, broker = load_facade(self.source.replace(old, new, 1))
                with self.assertRaises(AssertionError):
                    if name is None:
                        self.assert_rejected(module, broker, 'delivery_history',
                                             {'limit': True})
                    else:
                        self.assert_dispatch(module, broker, name)


if __name__ == '__main__':
    unittest.main()
