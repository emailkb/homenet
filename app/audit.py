"""Local, durable receipts for Homenet control operations. No passwords, headers or request bodies."""
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from uuid import uuid4


class ActionAudit:
    def __init__(self, path: Path):
        self.path = path

    def _write(self, sql, args):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS actions (id TEXT PRIMARY KEY, started INTEGER NOT NULL, finished INTEGER, action TEXT NOT NULL, target TEXT NOT NULL, outcome TEXT NOT NULL)')
            db.execute(sql, args)

    def call(self, action, target, fn, *args):
        if action not in {'block','unblock','rename','pause','resume','allow-domain','deny-domain'}:
            raise ValueError('unknown audit action')
        # No audit receipt -> no command. A process kill can leave a truthful pending receipt.
        key = uuid4().hex
        self._write('INSERT INTO actions VALUES (?, ?, NULL, ?, ?, ?)',
                    (key, int(time.time()), action, str(target)[:255], 'pending'))
        try:
            result = fn(*args)
        except Exception:
            # A timeout is not proof that the device did nothing. Never retry the command here.
            self._finish(key, 'not-confirmed')
            raise
        self._finish(key, 'acknowledged')
        return result

    def _finish(self, key, outcome):
        self._write('UPDATE actions SET finished=?, outcome=? WHERE id=?', (int(time.time()), outcome, key))
