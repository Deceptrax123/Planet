import sqlite3
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from reminder_scheduler import RetryLater, Scheduler

UTC = timezone.utc


def instant(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


class CursorProxy:
    def __init__(self, cursor, store, intercept):
        self.cursor = cursor
        self.store = store
        self.intercept = intercept

    def fetchall(self):
        rows = self.cursor.fetchall()
        if self.intercept and self.store.after_selection:
            callback = self.store.after_selection
            self.store.after_selection = None
            callback(self.store.db)
        return rows

    def __getattr__(self, name):
        return getattr(self.cursor, name)


class ConnectionProxy:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        self.store.db.__enter__()
        return self

    def __exit__(self, *args):
        return self.store.db.__exit__(*args)

    def execute(self, sql, parameters=()):
        cursor = self.store.db.execute(sql, parameters)
        intercept = sql.startswith('SELECT * FROM outbox WHERE status IN')
        return CursorProxy(cursor, self.store, intercept)


class MemoryStore:
    def __init__(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        self.after_selection = None
        self.db.executescript('''
            CREATE TABLE reminders (
                id TEXT PRIMARY KEY, text TEXT, due_at TEXT, status TEXT,
                allow_quiet INTEGER, delivery_channel TEXT, repeat TEXT,
                timezone TEXT
            );
            CREATE TABLE outbox (
                id TEXT PRIMARY KEY, reminder_id TEXT, text TEXT, due_at TEXT,
                status TEXT, delivery_channel TEXT, next_attempt TEXT,
                attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT,
                message_id TEXT, sent_at TEXT
            );
            CREATE TABLE notifications (id TEXT PRIMARY KEY, expires_at TEXT, image_url TEXT);
        ''')

    def connect(self):
        return ConnectionProxy(self)

    def add_reminder(self, allow_quiet=False):
        with self.db:
            self.db.execute(
                "INSERT INTO reminders VALUES (?, ?, ?, 'pending', ?, 'discord', 'none', 'UTC')",
                ('r1', 'test', '2026-12-04T17:29:50+00:00', int(allow_quiet)),
            )

    def outbox(self):
        return self.db.execute('SELECT * FROM outbox').fetchone()


class Sender:
    def __init__(self, fail_first=False):
        self.calls = []
        self.fail_first = fail_first

    def send(self, text, nonce, **kwargs):
        self.calls.append((text, nonce))
        if self.fail_first and len(self.calls) == 1:
            raise RetryLater(30)
        return 'message-id'


class SchedulerTimingTests(unittest.TestCase):
    def test_retry_crossing_quiet_hours_is_deferred_without_attempt(self):
        store = MemoryStore()
        store.add_reminder()
        sender = Sender(fail_first=True)
        scheduler = Scheduler(store, sender)
        scheduler.tick(instant('2026-12-04T17:29:50'))
        scheduler.tick(instant('2026-12-04T17:30:20'))
        self.assertEqual(len(sender.calls), 1)
        self.assertEqual(store.outbox()['attempts'], 1)
        self.assertEqual(store.outbox()['due_at'], '2026-12-05T03:30:00+00:00')
        scheduler.tick(instant('2026-12-05T03:30:00'))
        self.assertEqual(len(sender.calls), 2)
        self.assertEqual(store.outbox()['status'], 'sent')

    def test_allow_quiet_retry_proceeds(self):
        store = MemoryStore()
        store.add_reminder(allow_quiet=True)
        sender = Sender(fail_first=True)
        scheduler = Scheduler(store, sender)
        scheduler.tick(instant('2026-12-04T17:29:50'))
        scheduler.tick(instant('2026-12-04T17:30:20'))
        self.assertEqual(len(sender.calls), 2)
        self.assertEqual(store.outbox()['status'], 'sent')

    def test_stale_selection_cannot_claim_future_eligibility(self):
        for field in ('due_at', 'next_attempt'):
            with self.subTest(field=field):
                store = MemoryStore()
                sender = Sender()
                scheduler = Scheduler(store, sender)
                with store.db:
                    store.db.execute(
                        "INSERT INTO outbox (id, text, due_at, status, delivery_channel) VALUES (?, ?, ?, 'pending', 'discord')",
                        ('item', 'test', '2026-12-04T12:00:00+00:00'),
                    )
                def postpone(db):
                    db.execute('UPDATE outbox SET ' + field + '=? WHERE id=?',
                               ('2026-12-04T12:01:00+00:00', 'item'))
                store.after_selection = postpone
                scheduler.tick(instant('2026-12-04T12:00:00'))
                self.assertEqual(sender.calls, [])
                self.assertEqual(store.outbox()['attempts'], 0)
                scheduler.tick(instant('2026-12-04T12:01:00'))
                self.assertEqual(len(sender.calls), 1)
                self.assertEqual(store.outbox()['status'], 'sent')


if __name__ == '__main__':
    unittest.main()
