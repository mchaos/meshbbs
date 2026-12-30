import base64
import subprocess
import sys

import pytest

from radio.meshtastic_interface import RadioError
from radio.radio_check import parse_key, parse_node_id
from tests.fake_radio import USER_NODE, FakeRadio
from tests.test_end_to_end import ROOT

KEY = base64.b64encode(b"U" * 32).decode()


def tool(tmp_path, radio, *args):
    cfg = tmp_path / "c.yaml"
    cfg.write_text(f"radio: {{port: {radio.port}}}")
    return subprocess.Popen([sys.executable, "-u", "main.py", "--config", str(cfg), *args],
                            cwd=ROOT, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)


def test_check_shows_missing_key_and_live_messages(tmp_path):
    radio = FakeRadio()
    p = tool(tmp_path, radio, "--radio-check", "2")
    out = ""
    while "LISTENING" not in out:
        out += p.stdout.readline()
    radio.user_sends("secretword")
    out += p.communicate(timeout=15)[0]
    assert "!22222222  NO KEY" in out
    assert "!22222222 -> ME  DIRECT TEXT MESSAGE, decrypted OK" in out
    assert "secretword" not in out and p.returncode == 0


def test_add_key_is_stored_and_read_back(tmp_path):
    radio = FakeRadio()
    p = tool(tmp_path, radio, "--add-key", "!22222222", KEY)
    out = p.communicate(timeout=40)[0]
    assert "Done." in out and p.returncode == 0
    assert radio.keys[USER_NODE] == b"U" * 32


def test_add_key_replaces_an_old_key(tmp_path):
    radio = FakeRadio()
    radio.keys[USER_NODE] = b"O" * 32
    out = tool(tmp_path, radio, "--add-key", "!22222222", KEY).communicate(timeout=40)[0]
    assert "DIFFERENT" in out and radio.keys[USER_NODE] == b"U" * 32


@pytest.mark.parametrize("bad", ["", "hello", "!", "!ffffffff", "0"])
def test_bad_node_id(bad):
    with pytest.raises(RadioError):
        parse_node_id(bad)


@pytest.mark.parametrize("bad", ["", "abc", KEY[:-4], "not base64 !!"])
def test_bad_key(bad):
    with pytest.raises(RadioError):
        parse_key(bad)
