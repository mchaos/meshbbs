"""Runs the real program against the simulated radio. Covers the Phase 1 acceptance test."""
import os
import signal
import subprocess
import sys
import time

import pytest
import yaml

from tests.fake_radio import USER_NODE, FakeRadio

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class Program:
    def __init__(self, tmp_path, port, **traffic):
        self.log_path = tmp_path / "logs" / "meshbbs.log"
        parks = tmp_path / "parks.yaml"
        if not parks.exists():
            parks.write_text("parks: []\n")     # keep tests off the internet
        cfg = tmp_path / "config.yaml"
        cfg.write_text(yaml.safe_dump({
            "radio": {"port": str(port), "reconnect_min_seconds": 1, "reconnect_max_seconds": 1},
            "traffic": {"packet_delay_seconds": 0.1, "ack_timeout_seconds": 1, **traffic},
            "database": {"path": str(tmp_path / "data" / "bbs.db")},
            "logging": {"directory": str(tmp_path / "logs")},
        }))
        self.process = subprocess.Popen(
            [sys.executable, "main.py", "--config", str(cfg)], cwd=ROOT,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def log(self):
        return self.log_path.read_text() if self.log_path.exists() else ""

    def wait_for(self, words, count=1, timeout=20):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.log().count(words) >= count:
                return
            time.sleep(0.05)
        raise AssertionError(f"{words!r} not logged. Log:\n{self.log()}")


@pytest.fixture
def start(tmp_path):
    programs = []

    def run(port, **traffic):
        programs.append(Program(tmp_path, port, **traffic))
        return programs[-1]
    yield run
    for p in programs:
        p.process.kill()
        p.process.wait()


def test_acceptance_help_gets_a_reply(start):
    radio = FakeRadio()
    bbs = start(radio.port)
    bbs.wait_for("Radio connected as !11111111")
    radio.user_sends("HELP")
    assert "HELP, MENU, STATUS" in radio.replies(1)[0]
    packet = radio.sent[0]
    assert packet.to == USER_NODE and packet.want_ack and packet.hop_limit == 3
    bbs.wait_for("Packet 1/1 to !22222222 confirmed")
    radio.user_sends("status")
    text = radio.replies(2)[1]
    assert "Nodes known: 2" in text and "1 sent, 1 confirmed" in text


def test_public_and_odd_messages_get_no_reply(start):
    radio = FakeRadio()
    start(radio.port).wait_for("Radio connected")
    radio.user_sends("HELP", to=0xFFFFFFFF)
    radio.user_sends("HELP", emoji=1)
    radio.user_sends("HELP", age=3600)
    radio.user_sends(b"\xff\xfe\x00")
    radio.user_sends("INFO")
    assert "About" not in radio.replies(1)[0] and "MeshBBS v" in radio.replies(1)[0]
    time.sleep(1)
    assert len(radio.sent) == 1


@pytest.mark.parametrize("ack, words", [
    ("relay", "delivery not confirmed (relayed)"),
    (None, "delivery not confirmed (unconfirmed)"),
    ("nak", "failed: MAX_RETRANSMIT"),
])
def test_only_a_recipient_ack_counts_as_delivered(start, ack, words):
    radio = FakeRadio(ack=ack)
    bbs = start(radio.port)
    bbs.wait_for("Radio connected")
    radio.user_sends("HELP")
    bbs.wait_for(words)
    assert "confirmed\n" not in bbs.log()


def test_failed_packet_cancels_the_rest_of_the_reply(start):
    radio = FakeRadio(ack="nak")
    bbs = start(radio.port, max_packet_bytes=50)
    bbs.wait_for("Radio connected")
    radio.user_sends("HELP")
    bbs.wait_for("dropping the rest")
    time.sleep(1)
    assert len(radio.sent) == 1


def test_reconnects_after_unplug(start, tmp_path):
    link = tmp_path / "radio"
    first = FakeRadio()
    link.symlink_to(first.port)
    bbs = start(link)
    bbs.wait_for("Radio connected")
    first.unplug()
    bbs.wait_for("Radio connection lost")
    link.unlink()
    bbs.wait_for("does not exist")
    second = FakeRadio()
    link.symlink_to(second.port)
    bbs.wait_for("Radio connected", count=2)
    second.user_sends("STATUS")
    assert "1 reconnects" in second.replies(1)[0]


def test_full_radio_queue_cannot_jam_the_bbs(start, tmp_path):
    link = tmp_path / "radio"
    stuck = FakeRadio(queue_free=0)
    link.symlink_to(stuck.port)
    bbs = start(link)
    bbs.wait_for("Radio connected")
    stuck.user_sends("HELP")
    bbs.wait_for("ran HELP")
    time.sleep(1)
    assert not stuck.sent
    link.unlink()
    good = FakeRadio()
    link.symlink_to(good.port)
    stuck.unplug()
    bbs.wait_for("Radio connected", count=2)
    assert "MENU" in good.replies(1)[0]     # the waiting reply survived the reconnect


def test_starts_without_a_radio_and_stops_cleanly(start, tmp_path):
    bbs = start(tmp_path / "nothing")
    bbs.wait_for("Is the radio plugged in?")
    bbs.process.send_signal(signal.SIGTERM)
    assert bbs.process.wait(10) == 0


def test_stops_cleanly_while_connected(start):
    radio = FakeRadio()
    bbs = start(radio.port)
    bbs.wait_for("Radio connected")
    bbs.process.send_signal(signal.SIGTERM)
    assert bbs.process.wait(15) == 0


def test_message_text_is_never_logged(start):
    radio = FakeRadio()
    bbs = start(radio.port)
    bbs.wait_for("Radio connected")
    radio.user_sends("secretword please")
    radio.replies(1)
    bbs.wait_for("(unknown command)")
    assert "secretword" not in bbs.log().lower()


def test_console_mode(tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("")
    out = subprocess.run([sys.executable, "main.py", "--console", "--config", str(cfg)],
                         cwd=ROOT, input="menu\n1\n", capture_output=True, text=True)
    assert "1 [S]tatus" in out.stdout and "Up:" in out.stdout


def test_acceptance_register_restart_and_stay_registered(start, tmp_path):
    radio = FakeRadio()
    bbs = start(radio.port)
    bbs.wait_for("Radio connected")
    radio.user_sends("REGISTER Tux")
    assert "Welcome, Tux!" in radio.replies(1)[0]
    bbs.process.send_signal(signal.SIGTERM)
    assert bbs.process.wait(15) == 0
    tool = [sys.executable, "main.py", "--config", str(tmp_path / "config.yaml")]
    done = subprocess.run([*tool, "--set-role", "!22222222", "admin"], cwd=ROOT,
                          capture_output=True, text=True)
    assert "is now admin" in done.stdout, done.stderr
    assert "Saved" in subprocess.run([*tool, "--backup"], cwd=ROOT, capture_output=True,
                                     text=True).stdout

    bbs = start(radio.port)
    bbs.wait_for("Radio connected", count=2)
    radio.user_sends("ADMIN USERS")
    assert radio.replies(2)[1] == "Tux !22222222 admin"
    radio.user_sends("ADMIN", key=b"E" * 32)      # same node ID, wrong key
    assert "Unknown command" in radio.replies(3)[2]
    subprocess.run([*tool, "--reset-key", "!22222222"], cwd=ROOT, check=True)
    radio.user_sends("MENU", key=b"E" * 32)
    assert "Hi Tux." in radio.replies(4)[3]


def test_acceptance_weather_and_alert_over_the_mesh(tmp_path):
    """Real program, real HTTP, simulated radio and simulated Weather Service."""
    import http.server
    import json
    import threading

    from tests.fake_nws import FakeNws
    nws = FakeNws(int(time.time()))
    nws.add_alert("a1")

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            assert "MeshBBS/" in self.headers["User-Agent"]
            reply = nws.answer(self.path.split("?")[0])
            body = json.dumps(reply).replace("https://api.weather.gov", base).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    base = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    radio = FakeRadio(ack="relay")
    (tmp_path / "parks.yaml").write_text("parks: []\n")
    cfg = tmp_path / "config.yaml"
    cfg.write_text(yaml.safe_dump({
        "radio": {"port": radio.port}, "weather": {"location": "07462"},
        "traffic": {"packet_delay_seconds": 0.1, "ack_timeout_seconds": 1},
        "database": {"path": str(tmp_path / "bbs.db")},
        "logging": {"directory": str(tmp_path)}}))
    start_it = ("import sys, services.nws as n; n.BASE = sys.argv.pop(1); import main; "
                "sys.exit(main.main())")
    env = {**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
    p = subprocess.Popen([sys.executable, "-c", start_it, base, "--config", str(cfg)], cwd=ROOT,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    try:
        assert "NWS ALERT: Winter Storm Warning\nVernon, NJ" in radio.replies(1, 20)[0]
        assert radio.sent[0].to == 0xFFFFFFFF
        time.sleep(1)
        server.shutdown()                       # the internet goes away; the cache remains
        radio.user_sends("WEATHER")
        assert "73F (feels 74F), Mostly Cloudy" in radio.replies(2)[1]
        assert radio.sent[1].to == USER_NODE
    finally:
        p.terminate()
        assert p.wait(20) == 0
