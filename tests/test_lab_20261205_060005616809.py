import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from reminder_scheduler import RetryLater, Scheduler

UTC = timezone.utc


def instant(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


class Store:
    def __init__(self, path):
        self.path = path
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE reminders (
                    id TEXT PRIMARY KEY, text TEXT, due_at TEXT, status TEXT,
                    allow_quiet INTEGER, delivery_channel TEXT, repeat TEXT,
                    timezone TEXT
                );
                CREATE TABLE outbox (
                    id TEXT PRIMARY KEY, reminder_id TEXT, text TEXT, due_at TEXT,
                    status TEXT, delivery_channel TEXT, next_attempt TEXT,
                    attempts INTEGER DEFAULT 0, last_error TEXT, message_id TEXT,
                    sent_at TEXT
                );
                CREATE TABLE notifications (id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT);
            ''')

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db


class Sender:
    def __init__(self, failures=0, delay=120):
        self.failures = failures
        self.delay = delay
        self.calls = []

    def send(self, text, nonce, **kwargs):
        self.calls.append((text, nonce))
        if len(self.calls) <= self.failures:
            raise RetryLater(self.delay)
        return 'message-id'


class QuietHoursDeliveryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(str(Path(self.tmp.name) / 'test.sqlite'))

    def reminder(self, allow_quiet=0, repeat='none'):
        with self.store.connect() as db:
            db.execute('INSERT INTO reminders VALUES (?,?,?,?,?,?,?,?)',
                       ('r1', 'Take a break', instant('2026-12-05T17:29:00Z').isoformat(),
                        'pending', allow_quiet, 'discord', repeat, 'Asia/Kolkata'))

    def row(self, table):
        with self.store.connect() as db:
            return db.execute('SELECT * FROM ' + table).fetchone()

    def test_retry_defers_until_quiet_hours_end_and_then_advances_recurrence(self):
        self.reminder(repeat='daily')
        sender = Sender(failures=1)
        scheduler = Scheduler(self.store, sender)
        scheduler.tick(instant('2026-12-05T17:29:00Z'))
        initial = self.row('outbox')
        self.assertEqual((len(sender.calls), initial['status'], initial['attempts']), (1, 'retry', 1))
        self.assertEqual(self.row('reminders')['status'], 'queued')
        for timestamp in ('2026-12-05T17:31:00Z', '2026-12-06T03:29:00Z'):
            scheduler.tick(instant(timestamp))
            item = self.row('outbox')
            self.assertEqual((len(sender.calls), item['status'], item['attempts']), (1, 'retry', 1))
            self.assertEqual(item['id'], initial['id'])
            self.assertEqual(item['next_attempt'], initial['next_attempt'])
            self.assertEqual(self.row('reminders')['status'], 'queued')
        scheduler.tick(instant('2026-12-06T03:30:00Z'))
        self.assertEqual((len(sender.calls), self.row('outbox')['status']), (2, 'sent'))
        reminder = self.row('reminders')
        self.assertEqual(reminder['status'], 'pending')
        self.assertEqual(instant(reminder['due_at']), instant('2026-12-06T17:29:00Z'))

    def test_allow_quiet_retries_during_quiet_hours(self):
        self.reminder(allow_quiet=1)
        sender = Sender(failures=1)
        scheduler = Scheduler(self.store, sender)
        scheduler.tick(instant('2026-12-05T17:29:00Z'))
        scheduler.tick(instant('2026-12-05T17:31:00Z'))
        self.assertEqual((len(sender.calls), self.row('outbox')['status']), (2, 'sent'))

    def test_backoff_after_quiet_hours_is_preserved(self):
        self.reminder()
        sender = Sender(failures=1, delay=3600)
        scheduler = Scheduler(self.store, sender)
        scheduler.tick(instant('2026-12-05T17:29:00Z'))
        with self.store.connect() as db:
            db.execute('UPDATE outbox SET next_attempt=?', (instant('2026-12-06T04:00:00Z').isoformat(),))
        scheduler.tick(instant('2026-12-06T03:30:00Z'))
        self.assertEqual((len(sender.calls), self.row('outbox')['attempts']), (1, 1))
        scheduler.tick(instant('2026-12-06T04:00:00Z'))
        self.assertEqual((len(sender.calls), self.row('outbox')['status']), (2, 'sent'))

    def test_seeded_pending_is_deferred_and_ambiguous_is_untouched(self):
        self.reminder()
        with self.store.connect() as db:
            db.execute("UPDATE reminders SET status='queued'")
            db.execute('INSERT INTO outbox(id,reminder_id,text,due_at,status,delivery_channel) VALUES (?,?,?,?,?,?)',
                       ('pending', 'r1', 'reminder', instant('2026-12-05T17:00:00Z').isoformat(), 'pending', 'discord'))
            db.execute('INSERT INTO outbox(id,reminder_id,text,due_at,status,delivery_channel) VALUES (?,?,?,?,?,?)',
                       ('ambiguous', 'r1', 'reminder', instant('2026-12-05T17:00:00Z').isoformat(), 'ambiguous', 'discord'))
        sender = Sender()
        scheduler = Scheduler(self.store, sender)
        scheduler.tick(instant('2026-12-05T17:31:00Z'))
        self.assertEqual(sender.calls, [])
        with self.store.connect() as db:
            rows = {row['id']: row for row in db.execute('SELECT * FROM outbox')}
        self.assertEqual((rows['pending']['status'], rows['pending']['attempts']), ('pending', 0))
        self.assertEqual(instant(rows['pending']['due_at']), instant('2026-12-06T03:30:00Z'))
        self.assertEqual((rows['ambiguous']['status'], rows['ambiguous']['attempts']), ('ambiguous', 0))
        scheduler.tick(instant('2026-12-06T03:30:00Z'))
        self.assertEqual(len(sender.calls), 1)


if __name__ == '__main__':
    unittest.main()
