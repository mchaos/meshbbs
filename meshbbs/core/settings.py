"""Settings changed while the BBS runs, such as by ADMIN commands. Kept in the database."""
import json
import time

from database.database import audit


class Settings:
    def __init__(self, db, clock=time.time):
        self._db, self._clock = db, clock

    def get(self, key, default=None):
        row = self._db.one("SELECT value FROM settings WHERE key = ?", key)
        return json.loads(row["value"]) if row else default

    def set(self, key, value, actor=None, action=None):
        """`action` describes a change made by a person, for the audit log."""
        with self._db.change() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?, ?)",
                       (key, json.dumps(value), int(self._clock())))
            if action:
                audit(db, self._clock(), actor, action)
