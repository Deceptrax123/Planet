import importlib.util
from pathlib import Path
import sqlite3
import sys
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import patch


# Load the supplied scheduler with only its external adapter imports isolated.
# Scheduling, SQL transactions, eligibility, and retry handling remain real.
def load_scheduler():
    source = Path(__file__).resolve().parents[1] / 'app' / 'reminder_scheduler.py'
    store_module = types.ModuleType('assistant_store')
    store_module.Store = object
    store_module.now_iso = lambda: datetime.now(timezone.utc).isoformat()
    delivery_module = types.ModuleType('whatsapp_delivery')
    delivery_module.WhatsApp = object
    delivery_module.WhatsAppUnavailable = type('WhatsAppUnavailable', (Exception,), {})
    spec = importlib.util.spec_from_file_location('scheduler_quiet_hours_under_test', source)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {
        'assistant_store': store_module,
        'whatsapp_delivery': delivery_module,
    }):
        spec.loader.exec_module(module)
    return module


scheduler_module = load_scheduler()
BEFORE = datetime(2026, 1, 5, 17, 29, tzinfo=timezone.utc)
NIGHT = datetime(2026, 1, 5, 17, 31, tzinfo=timezone.utc)
MORNING = datetime(2026, 1, 6, 3, 30, tzinfo=timezone.utc)


class LocalStore:
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE reminders (
                id TEXT PRIMARY KEY, text TEXT, due_at TEXT, status TEXT,
                allow_quiet INTEGER, delivery_channel TEXT,
                repeat TEXT, timezone TEXT
            );
            CREATE TABLE outbox (
                id TEXT PRIMARY KEY, reminder_id TEXT, text TEXT,
                due_at TEXT, status TEXT, delivery_channel TEXT,
                attempts INTEGER DEFAULT 0, next_attempt TEXT,
                last_error TEXT, message_id TEXT, sent_at TEXT
            );
            CREATE TABLE notifications (
                id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT
            );
        ''')

    def connect(self):
        return self.db


class FakeSender:
    def __init__(self, retry_first=False):
        self.calls = []
        self.retry_first = retry_first

    def send(self, text, nonce, image_url=None):
        self.calls.append((text, nonce, image_url))
        if self.retry_first and len(self.calls) == 1:
            raise scheduler_module.RetryLater(120)
        return 'local-message'


class QuietHoursRegression(unittest.TestCase):
    def setUp(self):
        self.store = LocalStore()
        self.addCleanup(self.store.db.close)
        self.sender = FakeSender()
        self.scheduler = scheduler_module.Scheduler(self.store, self.sender)

    def reminder(self, allow=False, status='pending'):
        with self.store.connect() as db:
            db.execute('INSERT INTO reminders VALUES (?,?,?,?,?,?,?,?)', (
                'reminder', 'Check schedule', BEFORE.isoformat(), status,
                int(allow), 'discord', 'none', 'Asia/Kolkata',
            ))

    def pending_item(self, reminder_id='reminder'):
        with self.store.connect() as db:
            db.execute('''INSERT INTO outbox
                (id,reminder_id,text,due_at,status,delivery_channel)
                VALUES (?,?,?,?,?,?)''', (
                    'item', reminder_id, 'Check schedule', BEFORE.isoformat(),
                    'pending', 'discord',
                ))

    def item(self):
        return self.store.db.execute('SELECT * FROM outbox').fetchone()

    def test_retry_waits_until_morning_without_consuming_attempt(self):
        self.reminder()
        self.sender.retry_first = True
        self.scheduler.tick(BEFORE)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.item()['status'], 'retry')
        retry_at = self.item()['next_attempt']
        self.assertEqual(retry_at, NIGHT.isoformat())
        self.scheduler.tick(NIGHT)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.item()['due_at'], MORNING.isoformat())
        self.assertEqual(self.item()['next_attempt'], retry_at)
        self.assertEqual(self.item()['attempts'], 1)
        self.assertEqual(self.item()['status'], 'retry')
        self.scheduler.tick(MORNING)
        self.assertEqual(len(self.sender.calls), 2)
        self.assertEqual(self.item()['status'], 'sent')
        self.assertEqual(self.item()['attempts'], 2)
        status = self.store.db.execute('SELECT status FROM reminders').fetchone()[0]
        self.assertEqual(status, 'sent')

    def test_allow_quiet_retries_at_night(self):
        self.reminder(allow=True)
        self.sender.retry_first = True
        self.scheduler.tick(BEFORE)
        self.scheduler.tick(NIGHT)
        self.assertEqual(len(self.sender.calls), 2)
        self.assertEqual(self.item()['status'], 'sent')

    def test_pending_item_waits_until_morning(self):
        self.reminder(status='queued')
        self.pending_item()
        self.scheduler.tick(NIGHT)
        self.assertEqual(self.sender.calls, [])
        self.assertEqual(self.item()['status'], 'pending')
        self.assertEqual(self.item()['attempts'], 0)
        self.assertIsNone(self.item()['next_attempt'])
        self.assertEqual(self.item()['due_at'], MORNING.isoformat())
        self.scheduler.tick(MORNING)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.item()['status'], 'sent')

    def test_current_allow_quiet_setting_controls_delivery(self):
        for original, current in ((True, False), (False, True)):
            with self.subTest(original=original, current=current):
                with self.store.connect() as db:
                    db.execute('DELETE FROM outbox')
                    db.execute('DELETE FROM reminders')
                self.sender.calls.clear()
                self.sender.retry_first = True
                self.reminder(allow=original)
                self.scheduler.tick(BEFORE)
                with self.store.connect() as db:
                    db.execute('UPDATE reminders SET allow_quiet=?', (int(current),))
                self.scheduler.tick(NIGHT)
                self.assertEqual(len(self.sender.calls), 2 if current else 1)
                self.assertEqual(self.item()['status'], 'sent' if current else 'retry')

    def test_standalone_notification_retains_existing_policy(self):
        self.pending_item(reminder_id=None)
        with self.store.connect() as db:
            db.execute('INSERT INTO notifications VALUES (?,?,?)', (
                'item', MORNING.isoformat(), None,
            ))
        self.scheduler.tick(NIGHT)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.item()['status'], 'sent')

    def test_cancelled_or_snoozed_reminder_is_not_claimed(self):
        for status in ('cancelled', 'pending'):
            with self.subTest(status=status):
                with self.store.connect() as db:
                    db.execute('DELETE FROM outbox')
                    db.execute('DELETE FROM reminders')
                self.reminder(allow=True, status=status)
                self.pending_item()
                with self.store.connect() as db:
                    db.execute('UPDATE reminders SET due_at=?', (MORNING.isoformat(),))
                self.scheduler.tick(NIGHT)
                self.assertEqual(self.sender.calls, [])
                self.assertEqual(self.item()['attempts'], 0)


if __name__ == '__main__':
    unittest.main()
