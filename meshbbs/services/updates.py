"""Remembers when each internet source last worked, so users can be told how fresh it is."""


def record_update(db, source, now, problem=""):
    with db.change() as change:
        change.execute("INSERT OR IGNORE INTO updates (source) VALUES (?)", (source,))
        change.execute("UPDATE updates SET last_attempt = ?, last_error = ? WHERE source = ?",
                       (int(now), problem, source))
        if not problem:
            change.execute("UPDATE updates SET last_success = ? WHERE source = ?",
                           (int(now), source))


def last_update(db, source):
    """{'last_success', 'last_attempt', 'last_error'}; times are None if it never happened."""
    row = db.one("SELECT * FROM updates WHERE source = ?", source)
    return dict(row) if row else {"last_success": None, "last_attempt": None, "last_error": ""}
