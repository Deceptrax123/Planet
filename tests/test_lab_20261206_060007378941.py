import importlib.util
import sqlite3
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch


UTC = timezone.utc
ROOT = Path(__file__).resolve().parents[1]

# Load the real scheduler while replacing only its unrelated service imports.
store_module = types.ModuleType('assistant_store')
store_module.Store = object
store_module.now_iso = lambda: ''
whatsapp_module = types.ModuleType('whatsapp_delivery')
whatsapp_module.WhatsApp = object
whatsapp_module.WhatsAppUnavailable = type('WhatsAppUnavailable', (Exception,), {})
spec = importlib.util.spec_from_file_location('reminder_scheduler_under_test', ROOT / 'app' / 'reminder_scheduler.py')
scheduler_module = importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {'assistant_store': store_module, 'whatsapp_delivery': whatsapp_module}):
    spec.loader.exec_module(scheduler_module)


class Store:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE reminders (
                    id TEXT PRIMARY KEY, text TEXT, due_at TEXT, status TEXT,
                    allow_quiet INTEGER, delivery_channel TEXT, repeat TEXT, timezone TEXT
                );
                CREATE TABLE outbox (
                    id TEXT PRIMARY KEY, reminder_id TEXT, text TEXT, due_at TEXT,
                    status TEXT, delivery_channel TEXT, next_attempt TEXT,
                    attempts INTEGER DEFAULT 0, last_error TEXT, message_id TEXT, sent_at TEXT
                );
                CREATE TABLE notifications (id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT);
            ''')

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db


class Sender:
    def __init__(self, retry_first=False):
        self.calls = []
        self.retry_first = retry_first

    def send(self, text, nonce, **kwargs):
        self.calls.append((text, nonce, kwargs))
        if self.retry_first and len(self.calls) == 1:
            raise scheduler_module.RetryLater(120)
        return 'message-id'


class QuietHoursTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(str(Path(self.temp.name) / 'state.sqlite'))
        self.sender = Sender()
        self.scheduler = scheduler_module.Scheduler(self.store, self.sender)
        # These UTC times correspond to 22:59, 23:00, 23:01, and 09:00 in Kolkata.
        self.before = datetime(2026, 1, 1, 17, 29, tzinfo=UTC)
        self.start = self.before + timedelta(minutes=1)
        self.during = self.before + timedelta(minutes=2)
        self.end = datetime(2026, 1, 2, 3, 30, tzinfo=UTC)

    def reminder(self, due, allow=False, status='pending'):
        with self.store.connect() as db:
            db.execute('INSERT INTO reminders VALUES (?,?,?,?,?,?,?,?)',
                       ('r1', 'take a break', due.isoformat(), status, int(allow),
                        'discord', 'none', 'Asia/Kolkata'))

    def outbox(self):
        with self.store.connect() as db:
            return db.execute('SELECT * FROM outbox').fetchone()

    def test_retry_is_deferred_and_keeps_identity(self):
        self.reminder(self.before)
        self.sender.retry_first = True
        self.scheduler.tick(self.before)
        item_id = self.outbox()['id']
        self.assertEqual(len(self.sender.calls), 1)
        self.scheduler.tick(self.during)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.outbox()['id'], item_id)
        self.scheduler.tick(self.end)
        self.assertEqual(len(self.sender.calls), 2)
        self.assertEqual(self.sender.calls[-1][1], item_id)
        self.assertEqual(self.outbox()['status'], 'sent')

    def test_allow_quiet_permits_retry(self):
        self.reminder(self.before, allow=True)
        self.sender.retry_first = True
        self.scheduler.tick(self.before)
        self.scheduler.tick(self.during)
        self.assertEqual(len(self.sender.calls), 2)

    def test_pending_delivery_at_exact_boundaries(self):
        self.reminder(self.before, status='queued')
        with self.store.connect() as db:
            db.execute('INSERT INTO outbox (id,reminder_id,text,due_at,status,delivery_channel) VALUES (?,?,?,?,?,?)',
                       ('item', 'r1', 'reminder', self.before.isoformat(), 'pending', 'discord'))
        self.scheduler.tick(self.start)
        self.assertEqual(len(self.sender.calls), 0)
        self.assertEqual(self.outbox()['due_at'], self.end.isoformat())
        self.scheduler.tick(self.end)
        self.assertEqual(len(self.sender.calls), 1)

    def test_later_retry_deadline_is_preserved(self):
        self.reminder(self.before, status='queued')
        later = self.end + timedelta(hours=1)
        with self.store.connect() as db:
            db.execute('INSERT INTO outbox (id,reminder_id,text,due_at,status,delivery_channel,next_attempt) VALUES (?,?,?,?,?,?,?)',
                       ('item', 'r1', 'reminder', self.before.isoformat(), 'retry', 'discord', later.isoformat()))
        self.scheduler.tick(self.during)
        self.scheduler.tick(self.end)
        self.assertEqual(len(self.sender.calls), 0)
        self.assertEqual(self.outbox()['next_attempt'], later.isoformat())
        self.scheduler.tick(later)
        self.assertEqual(len(self.sender.calls), 1)

    def test_cancelled_reminder_is_not_claimed(self):
        self.reminder(self.before, status='cancelled')
        with self.store.connect() as db:
            db.execute('INSERT INTO outbox (id,reminder_id,text,due_at,status,delivery_channel) VALUES (?,?,?,?,?,?)',
                       ('item', 'r1', 'reminder', self.before.isoformat(), 'pending', 'discord'))
        self.scheduler.tick(self.during)
        self.assertEqual(len(self.sender.calls), 0)
        self.assertEqual(self.outbox()['status'], 'pending')

    def test_notification_only_is_not_deferred(self):
        with self.store.connect() as db:
            db.execute('INSERT INTO outbox (id,reminder_id,text,due_at,status,delivery_channel) VALUES (?,?,?,?,?,?)',
                       ('alert', None, 'alert', self.before.isoformat(), 'pending', 'discord'))
            db.execute('INSERT INTO notifications VALUES (?,?,?)',
                       ('alert', (self.end + timedelta(hours=1)).isoformat(), None))
        self.scheduler.tick(self.during)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.outbox()['status'], 'sent')


if __name__ == '__main__':
    unittest.main()
