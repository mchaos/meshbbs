"""Alerts on chosen channels, and answering !htux on channels."""
import base64
import subprocess
import sys

import pytest
from meshtastic.protobuf import apponly_pb2

from core.channels import Channels
from core.command_processor import Command
from core.permissions import Role
from core.settings import Settings
from core.user_manager import UserError
from database.database import Database
from radio.meshtastic_interface import IncomingMessage, RadioError
from radio.message_queue import BROADCAST
from radio.radio_check import parse_channel_link
from tests.fake_radio import FakeRadio
from tests.test_end_to_end import ROOT, start  # noqa: F401
from tests.test_users import EVE, TOM, TUX, UNKNOWN, BBS
from tests.test_weather import Rig

RADIO = {0: {"name": "", "private": False}, 1: {"name": "TuxNet", "private": True},
         3: {"name": "Hikers", "private": True}}


def make(radio=RADIO):
    return Channels(Settings(Database(":memory:")), 0, "!htux", lambda: radio)


# --- choosing channels ---------------------------------------------------------------------

def test_starts_with_alerts_on_the_main_channel_and_not_listening():
    c = make()
    assert c.alert_channels() == [0] and c.listening(0) == "off"
    assert c.describe() == ["0 (main) public: alerts", "1 TuxNet: not used", "3 Hikers: not used"]


def test_choices():
    c = make()
    c.change(1, "alerts", True, 1)
    c.change(0, "alerts", False, 1)
    c.change(1, "listen", "on", 1)
    c.change(3, "listen", "dm", 1)
    assert c.alert_channels() == [1] and c.listening(1) == "on" and c.listening(3) == "dm"
    assert c.describe()[1:] == ["1 TuxNet: alerts + listening", "3 Hikers: listening, DM"]
    with pytest.raises(UserError, match="no channel 2"):
        c.change(2, "alerts", True, 1)


def test_a_channel_that_moved_is_never_used_by_mistake():
    c = make(dict(RADIO))
    c.change(1, "alerts", True, 1)
    c.change(1, "listen", "on", 1)
    c.on_radio = lambda: {0: RADIO[0], 1: {"name": "Strangers", "private": False}}
    assert c.alert_channels() == [0] and c.listening(1) == "off"
    assert "1 CHANGED on the radio, not in use" in c.describe()
    c.change(1, "alerts", True, 1)                          # chosen again on purpose
    assert c.alert_channels() == [0, 1] and c.listening(1) == "off"
    c.on_radio = lambda: None
    assert c.alert_channels() == [0, 1]                     # unknown while disconnected


@pytest.mark.parametrize("text, command", [
    ("!htux menu", "menu"), ("!HTUX  weather 2", "weather 2"), ("!htux", "MENU"),
    ("!htuxmenu", None), ("hey !htux menu", None), ("menu", None), ("", None)])
def test_the_word(text, command):
    assert make().command_in(text) == command


@pytest.mark.parametrize("bad", ["htux", "!", "! x", "!" + "x" * 12, "!a b"])
def test_bad_words(bad):
    with pytest.raises(UserError):
        make().set_word(bad, 1)


# --- answering on channels --------------------------------------------------------------------

class Talk(BBS):
    def __init__(self):
        super().__init__()
        self.channels = make()
        self.handler._channels = self.channels
        self.replies, self._id = [], 0

    def add(self, reply):
        self.replies.append(reply)
        return super().add(reply)

    def shout(self, node, text, channel=1, broadcast=True):
        """Say something on a channel."""
        before, self._id = len(self.sent), self._id + 1
        self.handler.handle(IncomingMessage(node, text, False, channel=channel,
                                            packet_id=self._id, broadcast=broadcast))
        return self.sent[-1] if len(self.sent) > before else None


@pytest.fixture
def talk():
    t = Talk()

    t.users.set_role(TUX, Role.ADMIN, None)
    t.say(TUX, "REGISTER Tux")
    t.channels.change(1, "listen", "on", TUX)
    t.replies.clear()
    return t


def test_answers_on_the_channel_only_when_called(talk):
    text = talk.shout(TOM, "!htux menu")
    assert "[S]tatus" in text and text.endswith("(Start with !htux)")
    r = talk.replies[-1]
    assert (r.node, r.channel, r.requester, r.reply_to) == (BROADCAST, 1, TOM, 1)
    assert talk.shout(TOM, "hello all") is None
    assert talk.shout(TOM, "menu") is None
    assert talk.shout(TOM, "!htux menu", channel=0) is None         # not listening there
    assert talk.shout(TOM, "!htux menu", broadcast=False) is None   # someone else's DM


def test_private_commands_stay_private(talk):
    menu = talk.shout(TUX, "!htux menu")
    assert "rofile" not in menu and "sers" not in menu and "Hi Tux" not in menu
    for command in ("PROFILE", "REGISTER Bob", "USERS", "ADMIN USERS", "admin channel 1 listen off"):
        assert talk.shout(TUX, f"!htux {command}") == "Please send me that as a direct message."
    assert "ADMIN" not in talk.shout(TUX, "!htux help")
    assert talk.users.count() == 1 and talk.channels.listening(1) == "on"
    assert "Hi Tux" in talk.say(TUX, "MENU")


def test_dm_mode_answers_privately(talk):
    talk.channels.change(1, "listen", "dm", TUX)
    text = talk.shout(TOM, "!htux menu")
    r = talk.replies[-1]
    assert r.node == TOM and "Start with" not in text
    r.on_done(True)
    assert talk.replies[-1] is r
    r.on_done(False)
    assert talk.replies[-1].node == BROADCAST and "couldn't reach you" in talk.sent[-1]


def test_lists_on_a_channel_and_in_dms_are_separate(talk):
    p = talk.handler._processor
    p.register(Command("LIST", "", lambda r: r.offer("SHOW ") or "list"))
    p.register(Command("SHOW", "", lambda r: f"item {r.args}"))
    talk.shout(TOM, "!htux list")
    assert talk.shout(TOM, "!htux 2") == "item 2"
    assert "item" not in talk.say(TOM, "2")
    assert "item" not in talk.shout(EVE, "!htux 2")


def test_long_answers_page_on_the_channel(talk):
    talk.handler._processor.register(Command("LONG", "", lambda r: "word " * 300))
    assert talk.shout(TOM, "!htux LONG").endswith("!htux MORE for next")
    assert all(len(p.encode()) <= 200 for p in talk.replies[-1].packets)
    assert talk.shout(TOM, "!htux more").startswith("word")
    assert talk.say(TOM, "MORE") == "Nothing more to show."


def test_limits_on_channels(talk):
    answered = [talk.shout(node, "!htux info") for node in range(100, 115)]
    assert sum(a is not None for a in answered) == 10       # the channel's limit, in silence
    unknown = Talk()
    unknown.channels.change(1, "listen", "on", TUX)
    replies = [unknown.shout(TOM, f"!htux beep{i}") for i in range(5)]
    assert replies[:3] == [UNKNOWN + "\n(Start with !htux)"] * 3 and replies[3:] == [None, None]


def test_blocked_users_are_ignored_on_channels(talk):
    talk.say(TUX, "ADMIN BLOCK !6c80e13e")
    assert talk.shout(TOM, "!htux menu") is None


# --- alerts on several channels ------------------------------------------------------------------

def test_alerts_go_to_every_chosen_channel_and_count_once():
    rig = Rig()
    rig.weather.channels.on_radio = lambda: RADIO
    rig.weather.channels.change(1, "alerts", True, TUX)
    rig.nws.add_alert("a1")
    rig.alerts()
    assert sorted(r.channel for r in rig.out.replies) == [0, 1]
    assert "channels 0, 1" in rig.say("ADMIN ALERTS", TUX)
    first, second = rig.out.replies
    first.on_done(False)
    rig.alerts()
    assert len(rig.out.replies) == 2                        # still waiting for the second
    second.on_done(True)
    rig.out.replies.clear()
    rig.alerts()
    assert rig.out.replies == []


def test_no_channel_means_no_alerts_and_says_so():
    rig = Rig()
    rig.weather.channels.on_radio = lambda: RADIO
    rig.weather.channels.change(0, "alerts", False, TUX)
    rig.nws.add_alert("a1")
    rig.alerts()
    assert rig.out.replies == [] and "no channel!" in rig.say("ADMIN ALERTS", TUX)


# --- share links and the real program -----------------------------------------------------------------

def link(*names, preset=None):
    s = apponly_pb2.ChannelSet()
    for name in names:
        c = s.settings.add()
        c.name, c.psk = name, b"K" * 32 if name else b"\x01"
    if preset is not None:
        s.lora_config.use_preset, s.lora_config.modem_preset = True, preset
    return "https://meshtastic.org/e/#" + base64.urlsafe_b64encode(
        s.SerializeToString()).decode().rstrip("=")


@pytest.mark.parametrize("bad", ["", "https://meshtastic.org/e/#", "x#!!!", link(""), "#aGVsbG8"])
def test_bad_links(bad):
    with pytest.raises(RadioError):
        parse_channel_link(bad)


def test_add_channel_changes_nothing_else(tmp_path):
    radio = FakeRadio()
    cfg = tmp_path / "c.yaml"
    cfg.write_text(f"radio: {{port: {radio.port}}}")

    def add(*args):
        return subprocess.run([sys.executable, "main.py", "--config", str(cfg), "--add-channel",
                               link(*args, preset=4)], cwd=ROOT, text=True, timeout=60,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    done = add("", "TuxNet")
    assert "Added channel 1: TuxNet" in done.stdout and done.returncode == 0, done.stdout
    assert "different preset" in done.stdout
    assert radio.channels == {0: ("", b"\x01", 1), 1: ("TuxNet", b"K" * 32, 2)}
    assert radio.lora_changes == 0
    assert "already has a channel" in add("TuxNet").stdout


def test_over_the_mesh(start):  # noqa: F811
    radio = FakeRadio(ack="relay")
    radio.channels[1] = ("TuxNet", b"K" * 32, 2)
    bbs = start(radio.port)
    bbs.wait_for("Radio connected")
    radio.user_sends("REGISTER Tux")
    radio.replies(1)
    subprocess.run([sys.executable, "main.py", "--config", str(bbs.log_path.parent.parent /
                    "config.yaml"), "--set-role", "!22222222", "admin"], cwd=ROOT, check=True)
    radio.user_sends("ADMIN CHANNEL 1 LISTEN ON")
    assert "Listening on channel 1 for !htux" in radio.replies(2)[1]
    radio.user_sends("ADMIN CHANNELS")
    assert "1 TuxNet: listening" in radio.replies(3)[2]
    everyone = 0xFFFFFFFF
    radio.user_sends("menu", to=everyone, channel=1)
    radio.user_sends("!htux menu", to=everyone, channel=0)
    radio.user_sends("!htux menu", to=everyone, channel=1)
    assert "[W]eather" in radio.replies(4)[3]
    answer = radio.sent[3]
    assert answer.to == everyone and answer.channel == 1 and answer.decoded.reply_id
