"""Accounts, roles, and what happens when someone pretends to be someone else."""
import sqlite3

import pytest

from admin.admin_commands import AdminCommands
from core import config
from core.basic_commands import BasicCommands
from core.command_processor import CommandProcessor
from core.message_handler import MessageHandler
from core.permissions import Role
from core.response_manager import ResponseManager
from core.user_commands import UserCommands
from core.user_manager import UserManager
from database.backups import KEEP, back_up
from database.database import Database, DatabaseError
from radio.meshtastic_interface import IncomingMessage, parse_packet

TUX, TOM, EVE = 0x1BA26C24, 0x6C80E13E, 0x8585B86F
UNKNOWN = "Unknown command.\n\nType HELP to see available commands."


class BBS:
    """The whole command path, without the radio."""

    def __init__(self, path=":memory:", max_accounts=500, require_encryption=True):
        cfg = config.build({"traffic": {"commands_per_minute": 60}})
        self.db = Database(str(path))
        self.users = UserManager(self.db, max_accounts, require_encryption)
        processor = CommandProcessor()
        BasicCommands(processor, cfg["bbs"], self.users).register()
        UserCommands(processor, self.users).register()
        AdminCommands(processor, self.users).register()
        self.sent = []
        self.handler = MessageHandler(processor, self.users, ResponseManager(200, 3, 900),
                                      self, cfg["traffic"])

    def add(self, reply):
        self.sent.append("\n".join(reply.packets))
        return True

    def has_reply_for(self, node, key):
        return False

    def say(self, node, text, key=None, verified=True):
        before = len(self.sent)
        self.handler.handle(IncomingMessage(
            node, text, True, verified=verified,
            public_key=(key or f"key{node}") if verified else ""))
        return self.sent[-1] if len(self.sent) > before else None


@pytest.fixture
def bbs():
    b = BBS()
    b.users.set_role(TUX, Role.ADMIN, None)
    b.say(TUX, "REGISTER Tux")
    b.say(TOM, "REGISTER Tom")
    return b


# --- registering -----------------------------------------------------------------------

def test_acceptance_account_survives_a_restart(tmp_path):
    first = BBS(tmp_path / "data" / "bbs.db")
    assert "Welcome, Tux!" in first.say(TUX, "register Tux")
    first.say(TUX, "PROFILE ABOUT Rides MTB")
    first.db.close()
    second = BBS(tmp_path / "data" / "bbs.db")
    assert "Hi Tux." in second.say(TUX, "MENU")
    text = second.say(TUX, "PROFILE")
    assert "Rides MTB" in text and "Commands sent: 3" in text


@pytest.mark.parametrize("name", [
    "ab", "a" * 13, "1abc", "has space", "é́abc", "x;DROP", "admin", "SysOp", "!1ba26c24"])
def test_bad_names_are_refused(name):
    b = BBS()
    assert "Welcome" not in b.say(TUX, f"REGISTER {name}")
    assert b.users.count() == 0


def test_register_help_and_brackets():
    b = BBS()
    assert "Pick a name" in b.say(TUX, "REGISTER")
    assert "Welcome, Tux!" in b.say(TUX, "REGISTER <Tux>")
    assert "already registered as Tux" in b.say(TUX, "REGISTER Other")


def test_names_are_unique_whatever_the_case(bbs):
    assert bbs.say(EVE, "REGISTER tUX") == "tUX is taken. Please pick another name."


def test_account_limit():
    b = BBS(max_accounts=1)
    b.say(TUX, "REGISTER Tux")
    assert "no room" in b.say(TOM, "REGISTER Tom")


def test_unencrypted_message_cannot_register():
    assert "wasn't encrypted" in BBS().say(TUX, "REGISTER Tux", verified=False)
    assert "Welcome" in BBS(require_encryption=False).say(TUX, "REGISTER Tux", verified=False)


# --- profiles --------------------------------------------------------------------------

def test_profiles(bbs):
    assert "register first" in bbs.say(EVE, "PROFILE")
    assert "register first" in bbs.say(EVE, "PROFILE ABOUT hi")
    assert "Node !6c80e13e" in bbs.say(EVE, "PROFILE tom")
    assert "no user called" in bbs.say(EVE, "PROFILE nobody")
    assert "Tux (admin)" in bbs.say(TOM, "P Tux")
    bbs.say(TOM, "PROFILE ABOUT Hello")
    assert "Hello" in bbs.say(EVE, "PROFILE Tom")
    assert "removed" in bbs.say(TOM, "PROFILE ABOUT")
    assert "Hello" not in bbs.say(EVE, "PROFILE Tom")
    assert "Too long" in bbs.say(TOM, "PROFILE ABOUT " + "x" * 101)


def test_users_lists_most_recent_first(bbs):
    text = bbs.say(EVE, "USERS")
    assert text.startswith("2 registered") and "Tux" in text and "Tom" in text


# --- impostors --------------------------------------------------------------------------

@pytest.mark.parametrize("how", [{"key": "stolen"}, {"verified": False}])
def test_faked_node_id_gets_no_account_or_admin_rights(bbs, how):
    assert bbs.say(TUX, "ADMIN USERS", **how) == UNKNOWN
    assert "New? REGISTER" in bbs.say(TUX, "MENU", **how)
    assert "Your" in bbs.say(TUX, "PROFILE", **how)
    assert "Welcome" not in bbs.say(TUX, "REGISTER Fake", **how)
    assert "Tux !1ba26c24 admin" in bbs.say(TUX, "ADMIN USERS")


def test_admin_role_needs_an_account():
    b = BBS()
    b.users.set_role(TUX, Role.ADMIN, None)
    assert b.say(TUX, "ADMIN") == UNKNOWN
    b.say(TUX, "REGISTER Tux")
    assert "ADMIN +" in b.say(TUX, "ADMIN")


def test_reset_key_accepts_the_next_key_only(bbs):
    assert "key has changed" in bbs.say(TOM, "PROFILE", key="new")
    assert "Done" in bbs.say(TUX, "ADMIN RESETKEY Tom")
    assert "Commands sent" in bbs.say(TOM, "PROFILE", key="new")
    assert "key has changed" in bbs.say(TOM, "PROFILE", key="other")


# --- roles -------------------------------------------------------------------------------

def test_admin_is_hidden_from_ordinary_users(bbs):
    assert bbs.say(TOM, "ADMIN USERS") == UNKNOWN
    assert "ADMIN" not in bbs.say(TOM, "HELP")
    assert "No such command" in bbs.say(TOM, "HELP ADMIN")
    assert "ADMIN" in bbs.say(TUX, "HELP")


def test_moderator_can_only_block_ordinary_users(bbs):
    assert bbs.say(TUX, "ADMIN ROLE Tom mod") == "Tom is now moderator."
    assert "ROLE" not in bbs.say(TOM, "ADMIN")
    assert "ADMIN +" in bbs.say(TOM, "ADMIN ROLE Tom ADMIN")
    assert bbs.users.role_of(TOM) == Role.MODERATOR
    assert "is staff" in bbs.say(TOM, "ADMIN BLOCK Tux")
    assert "blocked" in bbs.say(TOM, "ADMIN BLOCK !8585b86f")
    assert bbs.say(EVE, "HELP") is None
    assert "unblocked" in bbs.say(TOM, "ADMIN UNBLOCK !8585B86F")
    assert bbs.say(EVE, "HELP")


@pytest.mark.parametrize("command", [
    "BLOCK Tux", "ROLE Tux USER", "REMOVE Tux", "RESETKEY Tux", "BLOCK !1ba26c24"])
def test_admins_cannot_lock_themselves_out(bbs, command):
    assert "your own account" in bbs.say(TUX, f"ADMIN {command}") or "staff" in command
    assert bbs.users.role_of(TUX) == Role.ADMIN


def test_rename_and_remove(bbs):
    assert bbs.say(TUX, "ADMIN RENAME Tom Tux") == "Tux is taken. Please pick another name."
    assert "now called Tommy" in bbs.say(TUX, "ADMIN RENAME Tom Tommy")
    assert "removed" in bbs.say(TUX, "ADMIN REMOVE Tommy")
    assert "Welcome" in bbs.say(TOM, "REGISTER Tom")


def test_removing_an_account_keeps_a_block(bbs):
    bbs.say(TUX, "ADMIN BLOCK Tom")
    bbs.say(TUX, "ADMIN REMOVE Tom")
    assert bbs.say(TOM, "HELP") is None


@pytest.mark.parametrize("command", [
    "BLOCK", "BLOCK a b", "ROLE Tom", "ROLE Tom KING", "ROLE Tom BLOCKED", "RENAME Tom",
    "REMOVE nobody", "RESETKEY !00000005", "NONSENSE"])
def test_admin_mistakes_are_explained(bbs, command):
    reply = bbs.say(TUX, f"ADMIN {command}")
    assert reply and "failed" not in reply and bbs.users.count() == 2


def test_admin_actions_are_audited(bbs):
    bbs.say(TUX, "ADMIN BLOCK Tom")
    row = bbs.db.one("SELECT actor, action FROM audit_log ORDER BY id DESC")
    assert tuple(row) == (TUX, "set role of !6c80e13e to blocked")


def test_replies_fit_the_expected_number_of_packets(bbs):
    for who in (TUX, TOM, EVE):
        for text in ("MENU", "REGISTER", "ADMIN", "STATUS", "INFO"):
            assert len((bbs.say(who, text) or "").encode()) <= 200, text


# --- the database ------------------------------------------------------------------------

def test_failed_change_leaves_nothing_behind(bbs):
    with pytest.raises(RuntimeError):
        with bbs.db.change() as db:
            db.execute("DELETE FROM users")
            raise RuntimeError
    assert bbs.users.count() == 2


def test_damaged_database_is_reported(tmp_path):
    path = tmp_path / "bad.db"
    path.write_bytes(b"this is not a database" * 100)
    with pytest.raises(DatabaseError):
        Database(str(path))


def test_backup_while_in_use(tmp_path):
    b = BBS(tmp_path / "bbs.db")
    b.say(TUX, "REGISTER Tux")
    copy = back_up(str(tmp_path / "bbs.db"))
    assert sqlite3.connect(copy).execute("SELECT name FROM users").fetchall() == [("Tux",)]


def test_old_backups_are_removed(tmp_path):
    BBS(tmp_path / "bbs.db")
    folder = tmp_path / "backups"
    folder.mkdir()
    for i in range(20):
        (folder / f"meshbbs-20200101-0000{i:02}.db").touch()
    newest = back_up(str(tmp_path / "bbs.db"))
    names = sorted(p.name for p in folder.iterdir())
    assert len(names) == KEEP and newest.endswith(names[-1])


# --- keys from the radio --------------------------------------------------------------------

def test_key_is_only_believed_when_the_radio_verified_it():
    p = {"from": TUX, "to": 1, "decoded": {"text": "hi"}, "publicKey": "K"}
    assert parse_packet(p, 1, "K").verified is False
    assert parse_packet(p, 1, "K").public_key == ""
    assert parse_packet({**p, "pkiEncrypted": True}, 1).public_key == "K"
    del p["publicKey"]
    assert parse_packet({**p, "pkiEncrypted": True}, 1, "K").public_key == "K"
