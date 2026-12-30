import os

import pytest

from core import config
from core.basic_commands import BasicCommands, format_duration
from core.command_processor import Command, CommandProcessor
from core.message_handler import MessageHandler, RateLimiter
from core.response_manager import ResponseManager, split_text
from core.user_commands import UserCommands
from core.user_manager import UserManager
from database.database import Database
from radio.meshtastic_interface import IncomingMessage, parse_packet

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ME, USER = 0x11111111, 0x22222222


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class FakeQueue:
    def __init__(self):
        self.items, self.busy = [], False

    def add(self, reply):
        self.items.append(reply)
        return True

    def has_reply_for(self, node, key):
        return self.busy and any(r.node == node and r.key == key for r in self.items)


@pytest.fixture
def bbs():
    cfg = config.build({})
    processor, out = CommandProcessor(), FakeQueue()
    users = UserManager(Database(":memory:"), 500, True)
    BasicCommands(processor, cfg["bbs"], users).register()
    UserCommands(processor, users).register()
    processor.register(Command("LONG", "test", lambda r: "\n".join(f"line {i} " + "x" * 90 for i in range(8))))
    responses = ResponseManager(200, 3, 900)
    handler = MessageHandler(processor, users, responses, out, cfg["traffic"], wall_clock=lambda: 10_000)
    handler.out = out
    return handler


def ask(bbs, text, **kw):
    before = len(bbs.out.items)
    bbs.handle(IncomingMessage(**{"sender": USER, "text": text, "direct": True, **kw}))
    new = bbs.out.items[before:]
    return new[0].packets if new else None


# --- configuration ---------------------------------------------------------------------

def test_example_config_matches_the_defaults():
    assert config.load(os.path.join(ROOT, "config", "config.example.yaml")) == config.DEFAULTS


@pytest.mark.parametrize("bad, words", [
    ({"radoi": {}}, "Unknown section"),
    ({"radio": {"prot": "x"}}, "Unknown setting"),
    ({"traffic": {"max_packet_bytes": 500}}, "between 50 and 230"),
    ({"traffic": {"packets_per_reply": 2.5}}, "whole number"),
    ({"traffic": {"packets_per_reply": "3"}}, "must be a number"),
    ({"radio": {"load_node_list": "yes"}}, "true or false"),
    ({"radio": {"reconnect_min_seconds": 90}}, "below"),
    ({"logging": {"level": "loud"}}, "logging.level"),
    ({"bbs": {"name": "n" * 31}}, "30 bytes"),
    (["x"], "sections"),
])
def test_bad_config_is_explained(bad, words):
    with pytest.raises(config.ConfigError, match=words):
        config.build(bad)


# --- packet splitting --------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "word " * 200, "é" * 500, "🏕️ trail " * 60, "line one\n" * 60, "x" * 1000,
])
@pytest.mark.parametrize("limit", [50, 200, 230])
def test_every_packet_fits_and_nothing_is_lost(text, limit):
    responses, collected = ResponseManager(limit, 3, 900), []
    packets = responses.packets(1, text)
    while packets:
        collected += packets
        assert all(len(p.encode()) <= limit for p in packets)
        packets = responses.more(1)
    assert "".join("".join(split_text(text, limit)).split()) == "".join(text.split())


def test_held_pages_expire():
    clock = Clock()
    responses = ResponseManager(50, 1, 900, clock)
    responses.packets(1, "word " * 100)
    clock.now += 901
    assert responses.more(1) is None


# --- commands ----------------------------------------------------------------------------

@pytest.mark.parametrize("text", ["HELP", "help", " Help ", "h", "?", "/help", "!HELP"])
def test_help_forms(bbs, text):
    packets = ask(bbs, text)
    assert "HELP, MENU, STATUS" in packets[0]
    assert len(packets) == 1


def test_menu_numbers_open_items(bbs):
    assert "1 [S]tatus" in ask(bbs, "MENU")[0]
    assert "Up: under 1m" in ask(bbs, "1")[0]
    assert "direct messages" in ask(bbs, "2")[0]


@pytest.mark.parametrize("text", ["0", "9", "9" * 200, "²", "DROP TABLE", "'; rm -rf /", "💥", "/"])
def test_unknown_input(bbs, text):
    assert ask(bbs, text) == ["Unknown command.\n\nType HELP to see available commands."]


def test_help_for_one_command(bbs):
    assert "Also: S" in ask(bbs, "help status")[0]
    assert "No such command" in ask(bbs, "help nope")[0]


def test_more_pages_through_a_long_reply(bbs):
    first = ask(bbs, "LONG")
    assert len(first) == 3 and first[-1].endswith("MORE for next")
    second, third = ask(bbs, "more"), ask(bbs, "MORE")
    everything = "".join(first + second + third)
    assert all(everything.count(f"line {i} ") == 1 for i in range(8))
    assert ask(bbs, "MORE") == ["Nothing more to show."]


def test_a_broken_command_does_not_stop_the_bbs(bbs):
    bbs._processor.register(Command("BOOM", "x", lambda r: 1 / 0))
    assert "failed" in ask(bbs, "BOOM")[0]
    assert ask(bbs, "HELP")


def test_command_words_cannot_clash():
    p = CommandProcessor()
    p.register(Command("AAA", "", str, ("A",)))
    with pytest.raises(ValueError):
        p.register(Command("A", "", str))


@pytest.mark.parametrize("seconds, text", [
    (5, "under 1m"), (65, "1m"), (3700, "1h 1m"), (90000, "1d 1h")])
def test_format_duration(seconds, text):
    assert format_duration(seconds) == text


# --- who gets an answer --------------------------------------------------------------------

@pytest.mark.parametrize("kw", [
    {"direct": False}, {"reaction": True}, {"received_at": 10_000 - 601}])
def test_ignored_messages(bbs, kw):
    assert ask(bbs, "HELP", **kw) is None


def test_message_from_radio_clock_ahead_is_answered(bbs):
    assert ask(bbs, "HELP", received_at=99_999)


def test_duplicate_packet_is_ignored(bbs):
    assert ask(bbs, "HELP", packet_id=7)
    assert ask(bbs, "HELP", packet_id=7) is None
    assert ask(bbs, "HELP", packet_id=7, sender=USER + 1)


def test_repeat_is_ignored_while_its_answer_waits(bbs):
    assert ask(bbs, "HELP")
    bbs.out.busy = True
    assert ask(bbs, "help") is None
    assert ask(bbs, "MENU")


def test_rate_limit_warns_once_and_is_per_user(bbs):
    for _ in range(8):
        assert "MENU" in ask(bbs, "HELP")[0]
    assert "Too many" in ask(bbs, "HELP")[0]
    assert ask(bbs, "HELP") is None
    assert ask(bbs, "HELP", sender=USER + 1)


def test_rate_limit_recovers():
    clock = Clock()
    limiter = RateLimiter(2, clock)
    assert [limiter.check(1) for _ in range(4)] == ["ok", "ok", "warn", "drop"]
    clock.now += 60
    assert limiter.check(1) == "ok"


def test_bot_loop_goes_quiet_and_recovers(bbs):
    replies = [ask(bbs, f"beep {i}") for i in range(5)]
    assert all(replies[:3]) and replies[3:] == [None, None]
    assert ask(bbs, "HELP")
    assert ask(bbs, "beep")


# --- packets from the library ----------------------------------------------------------------

def test_parse_packet():
    p = {"from": USER, "to": ME, "id": 5, "channel": 2, "decoded": {"text": "hi", "emoji": 1}}
    assert parse_packet(p, ME) == IncomingMessage(USER, "hi", True, 2, 5, 0, True)
    assert parse_packet({**p, "to": 0xFFFFFFFF}, ME).direct is False
    assert parse_packet({**p, "from": ME}, ME) is None
    assert parse_packet({"from": USER, "decoded": {}}, ME) is None
    assert parse_packet({}, ME) is None
