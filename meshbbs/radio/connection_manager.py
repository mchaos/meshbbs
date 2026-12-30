"""Keeps the radio connected, retrying for as long as it takes."""
import logging
import threading
import time

from radio.meshtastic_interface import MeshtasticRadio, RadioError

log = logging.getLogger("meshbbs.connection")


class ConnectionManager:
    def __init__(self, radio_config, on_message, stop):
        self._min = radio_config["reconnect_min_seconds"]
        self._max = radio_config["reconnect_max_seconds"]
        self._stop = stop
        self._lost = threading.Event()
        self._connected_at = None
        self._connections = 0
        self.radio = MeshtasticRadio(radio_config, on_message, self._lost.set)
        self.thread = threading.Thread(target=self._work, name="connection", daemon=True)

    def start(self):
        self.thread.start()

    @property
    def connected(self):
        return self.radio.connected

    def channels(self):
        return self.radio.channels

    def send_text(self, text, node, channel, reply_to=None):
        return self.radio.send_text(text, node, channel, reply_to)

    def wait_for_ack(self, packet_id, node, timeout):
        return self.radio.wait_for_ack(packet_id, node, timeout)

    def status(self):
        since = self._connected_at
        return {
            "connected": self.connected,
            "connected_for": time.monotonic() - since if since else 0,
            "reconnects": max(0, self._connections - 1),
            "nodes": self.radio.node_count,
        }

    def _work(self):
        delay = self._min
        while not self._stop.is_set():
            self._lost.clear()
            try:
                self.radio.open()
            except RadioError as e:
                log.error("%s Retrying in %ds.", e, delay)
                self._stop.wait(delay)
                delay = min(delay * 2, self._max)
                continue
            delay = self._min
            self._connections += 1
            self._connected_at = time.monotonic()
            log.info("Radio connected as !%08x", self.radio.node_number)
            while not self._stop.is_set() and self.radio.connected:
                self._lost.wait(1)
                if self._lost.is_set():
                    break
            self._connected_at = None
            if not self._stop.is_set():
                log.warning("Radio connection lost. Reconnecting in %ds.", delay)
            self.radio.close()
            self._stop.wait(delay)
