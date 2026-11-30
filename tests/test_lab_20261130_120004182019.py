"""Offline regression for stale outbox selection. Not executed here."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from reminder_scheduler import RetryLater, Scheduler


class ConnectionProxy:
    def __init__(self, connection):
        self.connection = connection
        self.selected_outbox = False

    def execute(self, sql, parameters=()):
        cursor = self.connection.execute(sql, parameters)
        if sql.startswith("SELECT * FROM outbox WHERE status IN"):
            self.selected_outbox = True
        return cursor


class SQLiteStore:
    def __init__(self, path):
        self.path = path
        self.after_selection = None

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        proxy = ConnectionProxy(connection)
        try:
            with connection:
                yield proxy
        finally:
            connection.close()
        if proxy.selected_outbox and self.after_selection is not None:
            callback = self.after_selection
            self.after_selection = None
            callback()


class RateLimitedSender:
    def __init__(self):
        self.calls = []

    def send(self, text, nonce):
        self.calls.append((text, nonce))
        if len(self.calls) == 1:
            raise RetryLater(60)
        return 'test-message'


class ClaimEligibilityTests(unittest.TestCase):
    def test_stale_selection_cannot_bypass_retry_deadline(self):
        at = datetime(2026, 1, 5, 6, 0, tzinfo=timezone.utc)
        deadline = at + timedelta(seconds=60)
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(str(Path(directory) / 'scheduler.sqlite'))
            with store.connect() as db:
                db.execute('CREATE TABLE reminders (id TEXT PRIMARY KEY, status TEXT, due_at TEXT)')
                db.execute('CREATE TABLE notifications (id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT)')
                db.execute('''CREATE TABLE outbox (
                    id TEXT PRIMARY KEY,
                    reminder_id TEXT,
                    text TEXT,
                    due_at TEXT,
                    status TEXT,
                    delivery_channel TEXT,
                    next_attempt TEXT,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT,
                    message_id TEXT,
                    sent_at TEXT
                )''')
                db.execute('''INSERT INTO outbox
                    (id, text, due_at, status, delivery_channel)
                    VALUES (?, ?, ?, ?, ?)''',
                    ('test-item', 'Test reminder', at.isoformat(), 'pending', 'discord'))

            sender = RateLimitedSender()
            tick_a = Scheduler(store, sender)
            tick_b = Scheduler(store, sender)
            # B has fetched its pending item and closed its read connection.
            # A now claims it and commits a future retry before B resumes.
            store.after_selection = lambda: tick_a.tick(at)
            tick_b.tick(at)

            with store.connect() as db:
                row = db.execute('SELECT * FROM outbox').fetchone()
            self.assertEqual(sender.calls, [('Test reminder', 'test-item')])
            self.assertEqual(row['status'], 'retry')
            self.assertEqual(row['attempts'], 1)
            self.assertEqual(row['next_attempt'], deadline.isoformat())

            tick_b.tick(deadline - timedelta(microseconds=1))
            self.assertEqual(len(sender.calls), 1)
            tick_b.tick(deadline)

            with store.connect() as db:
                row = db.execute('SELECT * FROM outbox').fetchone()
            self.assertEqual(sender.calls, [('Test reminder', 'test-item')] * 2)
            self.assertEqual(row['status'], 'sent')
            self.assertEqual(row['attempts'], 2)
            self.assertEqual(row['message_id'], 'test-message')
            self.assertEqual(row['sent_at'], deadline.isoformat())


if __name__ == '__main__':
    unittest.main()
