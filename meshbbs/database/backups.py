"""Makes safe copies of the database, even while the BBS is using it."""
import os
import sqlite3
import time

KEEP = 10


def back_up(path):
    """Copy the database into a 'backups' folder beside it. Returns the new file's path."""
    if not os.path.exists(path):
        raise FileNotFoundError(f"There is no database at {path} yet.")
    folder = os.path.join(os.path.dirname(path), "backups")
    os.makedirs(folder, mode=0o750, exist_ok=True)
    target = os.path.join(folder, time.strftime("meshbbs-%Y%m%d-%H%M%S.db"))
    partial = target + ".partial"
    source, copy = sqlite3.connect(path, timeout=10), sqlite3.connect(partial)
    try:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode=DELETE")      # leave one self-contained file
    finally:
        copy.close()
        source.close()
    os.replace(partial, target)
    saved = sorted(f for f in os.listdir(folder)
                   if f.startswith("meshbbs-") and f.endswith(".db"))
    for old in saved[:-KEEP]:
        os.remove(os.path.join(folder, old))
    return target
