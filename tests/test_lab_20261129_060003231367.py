"""Offline behavior tests; proposed, not executed."""
import sqlite3
import sys
import tempfile
import unittest
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from reminder_scheduler import RetryLater, Scheduler


BEFORE = datetime.fromisoformat('2026-11-29T17:29:00+00:00')  # 22:59 India
QUIET = datetime.fromisoformat('2026-11-29T17:31:00+00:00')   # 23:01 India
MORNING = datetime.fromisoformat('2026-11-30T03:30:00+00:00') # 09:00 India


class Database:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()


class FakeSender:
    def __init__(self):
        self.calls = []
        self.retry_once = False

    def send(self, text, nonce, image_url=None):
        self.calls.append((text, nonce, image_url))
        if self.retry_once:
            self.retry_once = False
            raise RetryLater(120)
        return 'fake-message'


class QuietHoursTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Database(str(Path(directory.name) / 'scheduler.sqlite'))
        with self.store.connect() as db:
            db.executescript('''
                CREATE TABLE reminders (
                    id TEXT PRIMARY KEY, text TEXT, due_at TEXT,
                    status TEXT, allow_quiet INTEGER, repeat TEXT,
                    timezone TEXT, delivery_channel TEXT
                );
                CREATE TABLE outbox (
                    id TEXT PRIMARY KEY, reminder_id TEXT, text TEXT,
                    due_at TEXT, status TEXT, delivery_channel TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt TEXT, last_error TEXT,
                    message_id TEXT, sent_at TEXT
                );
                CREATE TABLE notifications (
                    id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT
                );
            ''')
        self.sender = FakeSender()
        self.scheduler = Scheduler(self.store, self.sender)

    def reminder(self, allow=False, repeat='none', status='pending'):
        with self.store.connect() as db:
            db.execute('INSERT INTO reminders VALUES (?,?,?,?,?,?,?,?)',
                       ('reminder', 'test reminder', BEFORE.isoformat(), status,
                        int(allow), repeat, 'Asia/Kolkata', 'discord'))

    def item(self):
        with self.store.connect() as db:
            return db.execute('SELECT * FROM outbox').fetchone()

    def test_retry_waits_until_morning_and_preserves_recurrence_anchor(self):
        self.reminder(repeat='daily')
        self.sender.retry_once = True
        self.scheduler.tick(BEFORE)
        first = self.item()
        self.assertEqual(first['status'], 'retry')
        self.assertEqual(first['next_attempt'], QUIET.isoformat())
        self.assertEqual(first['attempts'], 1)

        self.scheduler.tick(QUIET)
        self.assertEqual(len(self.sender.calls), 1)
        deferred = self.item()
        self.assertEqual(deferred['status'], 'retry')
        self.assertEqual(deferred['due_at'], MORNING.isoformat())
        self.assertEqual(deferred['attempts'], 1)
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM reminders').fetchone()
        self.assertEqual(row['due_at'], BEFORE.isoformat())
        self.assertEqual(row['status'], 'queued')

        self.scheduler.tick(MORNING)
        self.assertEqual(len(self.sender.calls), 2)
        self.assertEqual(self.sender.calls[0][1], self.sender.calls[1][1])
        self.assertEqual(self.item()['status'], 'sent')
        with self.store.connect() as db:
            row = db.execute('SELECT * FROM reminders').fetchone()
        self.assertEqual(row['status'], 'pending')
        self.assertEqual(row['due_at'], '2026-11-30T17:29:00+00:00')

    def test_allow_quiet_retry_delivers_at_night(self):
        self.reminder(allow=True)
        self.sender.retry_once = True
        self.scheduler.tick(BEFORE)
        self.scheduler.tick(QUIET)
        self.assertEqual(len(self.sender.calls), 2)
        self.assertEqual(self.item()['status'], 'sent')
        self.assertEqual(self.item()['attempts'], 2)

    def test_already_pending_outbox_waits_until_morning(self):
        self.reminder(status='queued')
        with self.store.connect() as db:
            db.execute('''INSERT INTO outbox
                (id,reminder_id,text,due_at,status,delivery_channel)
                VALUES (?,?,?,?,?,?)''',
                ('pending-item', 'reminder', 'test reminder',
                 BEFORE.isoformat(), 'pending', 'discord'))
        self.scheduler.tick(QUIET)
        self.assertEqual(self.sender.calls, [])
        self.assertEqual(self.item()['due_at'], MORNING.isoformat())
        self.assertEqual(self.item()['attempts'], 0)
        self.scheduler.tick(MORNING)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.item()['status'], 'sent')

    def test_notification_without_reminder_keeps_existing_policy(self):
        with self.store.connect() as db:
            db.execute('''INSERT INTO outbox
                (id,text,due_at,status,delivery_channel)
                VALUES (?,?,?,?,?)''',
                ('notification', 'test alert', BEFORE.isoformat(),
                 'pending', 'discord'))
            db.execute('INSERT INTO notifications VALUES (?,?,?)',
                       ('notification', MORNING.isoformat(), None))
        self.scheduler.tick(QUIET)
        self.assertEqual(len(self.sender.calls), 1)
        self.assertEqual(self.item()['status'], 'sent')

    def test_recovery_does_not_retry_ambiguous_send(self):
        self.reminder(status='queued')
        with self.store.connect() as db:
            db.execute('''INSERT INTO outbox
                (id,reminder_id,text,due_at,status,delivery_channel)
                VALUES (?,?,?,?,?,?)''',
                ('interrupted', 'reminder', 'test reminder',
                 BEFORE.isoformat(), 'sending', 'discord'))
        self.scheduler.recover()
        self.scheduler.tick(MORNING)
        self.assertEqual(self.sender.calls, [])
        self.assertEqual(self.item()['status'], 'ambiguous')


if __name__ == '__main__':
    unittest.main()
