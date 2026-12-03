import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from reminder_scheduler import RetryLater, Scheduler

UTC = timezone.utc


class TestStore:
    def __init__(self, path):
        self.path = path

    def connect(self):
        db = sqlite3.connect(self.path)
        db.row_factory = sqlite3.Row
        return db


class FakeSender:
    def __init__(self):
        self.calls = []

    def send(self, text, nonce):
        self.calls.append(nonce)
        if len(self.calls) == 1:
            raise RetryLater(120)
        return 'message-1'


class ReminderQuietHoursTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = TestStore(str(Path(self.tmp.name) / 'state.sqlite'))
        with self.store.connect() as db:
            db.executescript('''
                CREATE TABLE reminders (
                    id TEXT PRIMARY KEY, text TEXT, due_at TEXT, status TEXT,
                    allow_quiet INTEGER, delivery_channel TEXT, repeat TEXT, timezone TEXT
                );
                CREATE TABLE outbox (
                    id TEXT PRIMARY KEY, reminder_id TEXT, text TEXT, due_at TEXT,
                    status TEXT, delivery_channel TEXT, next_attempt TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
                    message_id TEXT, sent_at TEXT
                );
                CREATE TABLE notifications (id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT);
            ''')
        self.sender = FakeSender()
        self.scheduler = Scheduler(self.store, self.sender)
        self.before_quiet = datetime(2026, 12, 3, 17, 29, tzinfo=UTC)
        self.quiet_start = datetime(2026, 12, 3, 17, 31, tzinfo=UTC)
        self.before_open = datetime(2026, 12, 4, 3, 29, tzinfo=UTC)
        self.open = datetime(2026, 12, 4, 3, 30, tzinfo=UTC)

    def seed(self, allow_quiet=False):
        with self.store.connect() as db:
            db.execute(
                'INSERT INTO reminders VALUES (?,?,?,?,?,?,?,?)',
                ('r1', 'check this', self.before_quiet.isoformat(), 'pending',
                 int(allow_quiet), 'discord', 'none', 'Asia/Kolkata'),
            )

    def outbox(self):
        with self.store.connect() as db:
            return dict(db.execute('SELECT * FROM outbox').fetchone())

    def test_retry_waits_until_quiet_hours_end_without_changing_backoff(self):
        self.seed()
        self.scheduler.tick(self.before_quiet)
        first = self.outbox()
        self.assertEqual(first['attempts'], 1)
        self.assertEqual(first['status'], 'retry')
        self.assertEqual(first['next_attempt'], self.quiet_start.isoformat())
        self.assertEqual(self.sender.calls, [first['id']])

        for instant in (self.quiet_start, self.before_open):
            self.scheduler.tick(instant)
            current = self.outbox()
            self.assertEqual(current['id'], first['id'])
            self.assertEqual(current['status'], 'retry')
            self.assertEqual(current['attempts'], 1)
            self.assertEqual(current['next_attempt'], first['next_attempt'])
            self.assertEqual(self.sender.calls, [first['id']])

        self.scheduler.tick(self.open)
        sent = self.outbox()
        self.assertEqual(sent['id'], first['id'])
        self.assertEqual(sent['status'], 'sent')
        self.assertEqual(sent['attempts'], 2)
        self.assertEqual(self.sender.calls, [first['id'], first['id']])

    def test_allow_quiet_permits_retry_at_2301(self):
        self.seed(allow_quiet=True)
        self.scheduler.tick(self.before_quiet)
        first = self.outbox()
        self.scheduler.tick(self.quiet_start)
        self.assertEqual(self.outbox()['status'], 'sent')
        self.assertEqual(self.sender.calls, [first['id'], first['id']])

    def test_later_backoff_still_blocks_at_0900(self):
        self.seed()
        self.scheduler.tick(self.before_quiet)
        first = self.outbox()
        later = datetime(2026, 12, 4, 3, 31, tzinfo=UTC)
        with self.store.connect() as db:
            db.execute('UPDATE outbox SET next_attempt=? WHERE id=?',
                       (later.isoformat(), first['id']))
        self.scheduler.tick(self.open)
        current = self.outbox()
        self.assertEqual(current['status'], 'retry')
        self.assertEqual(current['attempts'], 1)
        self.assertEqual(current['next_attempt'], later.isoformat())
        self.assertEqual(self.sender.calls, [first['id']])
        self.scheduler.tick(later)
        self.assertEqual(self.outbox()['status'], 'sent')


if __name__ == '__main__':
    unittest.main()
