"""Accounts, and working out who sent a message.

A node number on its own proves nothing, because it can be faked. Meshtastic encrypts direct
messages with the sender's key, so an account belongs to a node number AND the key its radio
had when it registered. A message that does not match is treated as coming from a stranger.
"""
import logging
import re
import sqlite3
import time
from dataclasses import dataclass
from typing import Optional

from core.permissions import Role
from database.database import audit

log = logging.getLogger("meshbbs.users")

NAME_RULE = "3-12 letters, digits, - or _, starting with a letter"
NAME_PATTERN = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,11}")
RESERVED = {"ABOUT", "ADMIN", "ADMINISTRATOR", "ALL", "ANONYMOUS", "BBS", "EVERYONE", "GUEST",
            "MESHBBS", "MOD", "MODERATOR", "OPERATOR", "ROOT", "SYSOP", "SYSTEM"}
MAX_ABOUT_BYTES = 100


class UserError(Exception):
    """Something the user can fix. The message is shown to them."""


@dataclass(frozen=True)
class User:
    node: int
    name: str
    public_key: str
    about: str
    registered_at: int
    last_active: int
    message_count: int


@dataclass(frozen=True)
class Caller:
    """The sender of one message, as far as the BBS can tell."""
    node: int
    role: Role = Role.USER
    user: Optional[User] = None         # set only when the sender is proven to be this user
    public_key: str = ""
    verified: bool = False              # the message was encrypted with the sender's key
    public: bool = False                # sent on a channel: unproven, and others can read it
    problem: str = ""                   # why a registered node was not recognised


def _user(row):
    return User(**dict(row)) if row else None


class UserManager:
    def __init__(self, db, max_accounts, require_encryption, clock=time.time):
        self._db, self._max = db, max_accounts
        self._require_encryption = require_encryption
        self._clock = clock

    # --- who is this? ---------------------------------------------------------------

    def identify(self, node, public_key="", verified=False):
        role, user = self.role_of(node), self.get(node)
        trusted = verified or not self._require_encryption
        problem = ""
        if user and not trusted:
            problem = "Your message wasn't encrypted with your radio's key, so I can't " \
                      "tell it's you. Check that your radio has a public key."
        elif user and user.public_key and user.public_key != public_key:
            problem = f"Your radio's key has changed since {user.name} registered. Ask the " \
                      "BBS operator to reset it."
        if problem:
            log.warning("!%08x does not match the key of its account", node)
            user = None
        if user is None and role > Role.USER:
            role = Role.USER            # extra rights need a proven account
        return Caller(node, role, user, public_key, verified, problem=problem)

    def on_channel(self, node):
        """The sender of a channel message. Anyone could fake it, so it gets no account."""
        return Caller(node, min(self.role_of(node), Role.USER), public=True)

    def role_of(self, node):
        row = self._db.one("SELECT role FROM permissions WHERE node = ?", node)
        return Role[row["role"].upper()] if row else Role.USER

    def get(self, node):
        return _user(self._db.one("SELECT * FROM users WHERE node = ?", node))

    def by_name(self, name):
        return _user(self._db.one("SELECT * FROM users WHERE name = ?", name))

    def everyone(self):
        """Most recently active first."""
        return [_user(r) for r in
                self._db.all("SELECT * FROM users ORDER BY last_active DESC, name")]

    def count(self):
        return self._db.one("SELECT count(*) AS n FROM users")["n"]

    # --- changes users make -----------------------------------------------------------

    def register(self, caller, name):
        if caller.problem:
            raise UserError(caller.problem)
        if caller.user:
            raise UserError(f"You're already registered as {caller.user.name}.")
        if self._require_encryption and not caller.verified:
            raise UserError("Your message wasn't encrypted with your radio's key, so I can't "
                            "register you. Update your radio's firmware and try again.")
        self._check_name(name)
        if self.count() >= self._max:
            raise UserError("This BBS has no room for more accounts. Tell the operator.")
        now = int(self._clock())
        with self._name_must_be_free(name), self._db.change() as db:
            db.execute("INSERT INTO users (node, name, public_key, registered_at, last_active)"
                       " VALUES (?, ?, ?, ?, ?)",
                       (caller.node, name, caller.public_key, now, now))
        log.info("!%08x registered as %s", caller.node, name)

    def touch(self, user):
        """Count a message from this user and note the time."""
        with self._db.change() as db:
            db.execute("UPDATE users SET last_active = ?, message_count = message_count + 1"
                       " WHERE node = ?", (int(self._clock()), user.node))

    def set_about(self, user, text):
        text = "".join(c for c in text if c.isprintable())
        if len(text.encode()) > MAX_ABOUT_BYTES:
            raise UserError(f"Too long. The limit is {MAX_ABOUT_BYTES} characters, and emoji "
                            "count as about 4.")
        with self._db.change() as db:
            db.execute("UPDATE users SET about = ? WHERE node = ?", (text, user.node))

    # --- changes staff make. `actor` is a node number, or None for the Pi itself ---------

    def set_role(self, node, role, actor):
        with self._db.change() as db:
            if role == Role.USER:
                db.execute("DELETE FROM permissions WHERE node = ?", (node,))
            else:
                db.execute("INSERT OR REPLACE INTO permissions (node, role, granted_by,"
                           " granted_at) VALUES (?, ?, ?, ?)",
                           (node, role.label, actor, int(self._clock())))
            self._audit(db, actor, f"set role of !{node:08x} to {role.label}")

    def rename(self, user, name, actor):
        self._check_name(name)
        with self._name_must_be_free(name), self._db.change() as db:
            db.execute("UPDATE users SET name = ? WHERE node = ?", (name, user.node))
            self._audit(db, actor, f"renamed {user.name} (!{user.node:08x}) to {name}")

    def reset_key(self, user, actor):
        """Trust whatever key this radio uses next."""
        with self._db.change() as db:
            db.execute("UPDATE users SET public_key = '' WHERE node = ?", (user.node,))
            self._audit(db, actor, f"reset the key of {user.name} (!{user.node:08x})")

    def pin_key(self, user, public_key):
        with self._db.change() as db:
            db.execute("UPDATE users SET public_key = ? WHERE node = ? AND public_key = ''",
                       (public_key, user.node))
        log.info("Stored a new key for %s", user.name)

    def remove(self, user, actor):
        """Delete an account. A block stays in place."""
        with self._db.change() as db:
            db.execute("DELETE FROM users WHERE node = ?", (user.node,))
            db.execute("DELETE FROM permissions WHERE node = ? AND role != 'blocked'",
                       (user.node,))
            self._audit(db, actor, f"removed {user.name} (!{user.node:08x})")

    # --- helpers --------------------------------------------------------------------

    def _audit(self, db, actor, action):
        audit(db, self._clock(), actor, action)

    @staticmethod
    def _check_name(name):
        if not NAME_PATTERN.fullmatch(name):
            raise UserError(f"That name won't work. Use {NAME_RULE}.")
        if name.upper() in RESERVED:
            raise UserError(f"{name} is reserved. Please pick another name.")

    @staticmethod
    def _name_must_be_free(name):
        return _NameMustBeFree(name)


class _NameMustBeFree:
    """Turns the database's 'already exists' error into a message for the user."""

    def __init__(self, name):
        self._name = name

    def __enter__(self):
        return self

    def __exit__(self, kind, error, trace):
        if kind and issubclass(kind, sqlite3.IntegrityError):
            raise UserError(f"{self._name} is taken. Please pick another name.") from None
        return False
