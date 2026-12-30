"""Opens the SQLite database, keeps its layout current, and shares it between threads."""
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager

from database.models import MIGRATIONS

log = logging.getLogger("meshbbs.database")


def audit(db, at, actor, action):
    """Record what someone did. `actor` is a node number, or None for the Pi itself."""
    db.execute("INSERT INTO audit_log (at, actor, action) VALUES (?, ?, ?)",
               (int(at), actor, action))
    log.info("%s %s", f"!{actor:08x}" if actor else "The Pi's owner", action)


class DatabaseError(Exception):
    """The database cannot be opened."""


class Database:
    def __init__(self, path):
        """`path` may be ':memory:' for a temporary database."""
        self._lock = threading.RLock()
        try:
            if path != ":memory:":
                os.makedirs(os.path.dirname(path), mode=0o750, exist_ok=True)
            self._db = sqlite3.connect(path, timeout=10, isolation_level=None,
                                       check_same_thread=False)
            self._db.row_factory = sqlite3.Row
            # WAL with FULL sync: a power cut cannot corrupt the file or undo a saved change.
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA foreign_keys=ON")
            health = self._db.execute("PRAGMA quick_check(1)").fetchone()[0]
            if health != "ok":
                raise DatabaseError(f"{path} is damaged ({health}). Restore a backup; see "
                                    "'Restore the database' in README.md.")
            self._migrate(logging.DEBUG if path == ":memory:" else logging.INFO)
        except (OSError, sqlite3.Error) as e:
            raise DatabaseError(f"Cannot open the database {path}: {e}") from None

    def _migrate(self, level):
        version = self._db.execute("PRAGMA user_version").fetchone()[0]
        if version > len(MIGRATIONS):
            log.warning("The database was made by a newer version of MeshBBS")
        for number, script in enumerate(MIGRATIONS[version:], version + 1):
            log.log(level, "Updating the database to layout %d", number)
            try:
                self._db.executescript(
                    f"BEGIN IMMEDIATE; {script} PRAGMA user_version={number}; COMMIT;")
            except sqlite3.Error:
                if self._db.in_transaction:
                    self._db.execute("ROLLBACK")
                raise

    @contextmanager
    def change(self):
        """Everything inside happens together or not at all."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            try:
                yield self._db
            except BaseException:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def all(self, sql, *values):
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    def one(self, sql, *values):
        with self._lock:
            return self._db.execute(sql, values).fetchone()

    def close(self):
        with self._lock:
            self._db.close()
