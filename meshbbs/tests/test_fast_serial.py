"""Messages must survive the radio's debug text even when the Pi is slow."""
import time

import pytest
import serial
from meshtastic.serial_interface import SerialInterface
from pubsub import pub

from radio.fast_serial import FastSerialInterface
from tests.fake_radio import FakeRadio


def received_on_slow_pi(kind, monkeypatch, messages=5):
    """Send messages while each port read takes as long as on a very slow computer."""
    radio = FakeRadio()
    iface = kind(radio.port, timeout=10)
    got = []

    def heard(packet, interface):
        got.append(packet["decoded"]["text"])

    pub.subscribe(heard, "meshtastic.receive.text")
    real = serial.Serial.read

    def slow_read(self, size=1):
        time.sleep(0.0003)
        return real(self, size)

    monkeypatch.setattr(serial.Serial, "read", slow_read)
    try:
        lost = sum(radio.message_with_debug_text(f"m{i}", 400) for i in range(messages))
        time.sleep(1)
    finally:
        monkeypatch.undo()
        iface.close()
    return got, lost


def test_library_alone_loses_data(monkeypatch):
    got, lost = received_on_slow_pi(SerialInterface, monkeypatch)
    assert lost > 0 and len(got) < 5, "the library got faster; fast_serial.py may not be needed"


def test_fast_serial_loses_nothing(monkeypatch):
    got, lost = received_on_slow_pi(FastSerialInterface, monkeypatch)
    assert lost == 0 and got == [f"m{i}" for i in range(5)]


def test_packet_split_across_reads(monkeypatch):
    radio = FakeRadio()
    iface = FastSerialInterface(radio.port, timeout=10)
    got = []

    def heard(packet, interface):
        got.append(packet["decoded"]["text"])

    pub.subscribe(heard, "meshtastic.receive.text")
    real, frames = radio._to_host, []
    radio._to_host = frames.append
    radio.user_sends("split")
    radio._to_host = real
    body = frames[0].SerializeToString()
    for byte in b"DEBUG text\r\n\x94\x94" + b"junk" + bytes([0x94, 0xC3, 0, len(body)]) + body:
        radio.usb_write(bytes([byte]))
        time.sleep(0.002)
    time.sleep(0.5)
    iface.close()
    assert got == ["split"]
