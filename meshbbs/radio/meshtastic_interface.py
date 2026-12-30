"""All use of the Meshtastic library while the BBS runs. (radio_check.py is a manual tool.)

Written against meshtastic 2.7.11. Check the points marked LIBRARY when upgrading it.
"""
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import meshtastic.util
from pubsub import pub

from radio.fast_serial import FastSerialInterface
from radio.message_queue import BROADCAST

log = logging.getLogger("meshbbs.radio")


class RadioError(Exception):
    """The radio could not be found, opened, or used."""


@dataclass(frozen=True)
class IncomingMessage:
    sender: int
    text: str
    direct: bool
    channel: int = 0
    packet_id: int = 0
    received_at: int = 0        # Unix time from the radio, or 0 if its clock is not set
    reaction: bool = False
    verified: bool = False      # the radio decrypted it with the sender's own key
    public_key: str = ""        # that key, in base64
    broadcast: bool = False     # sent to everyone on `channel`


def parse_packet(packet, my_number, known_key=""):
    """Turn a library packet into an IncomingMessage, or None if it isn't usable text."""
    data = packet.get("decoded") or {}
    sender, text = packet.get("from"), data.get("text")
    if not isinstance(sender, int) or not isinstance(text, str):
        return None
    if not sender or sender == my_number:
        return None
    return IncomingMessage(
        sender=sender,
        text=text,
        direct=my_number is not None and packet.get("to") == my_number,
        broadcast=packet.get("to") == BROADCAST,
        channel=packet.get("channel", 0),
        packet_id=packet.get("id", 0),
        received_at=packet.get("rxTime", 0),
        reaction=bool(data.get("emoji")),
        verified=bool(packet.get("pkiEncrypted")),
        public_key=(packet.get("publicKey") or known_key) if packet.get("pkiEncrypted") else "",
    )


class MeshtasticRadio:
    """One radio at a time. `on_message(IncomingMessage)`; `on_lost()` when the link drops."""

    def __init__(self, radio_config, on_message, on_lost):
        self._cfg, self._on_message, self._on_lost = radio_config, on_message, on_lost
        self._iface = None
        self._acks = OrderedDict()          # packet id: {sender node: error name}
        self._ack_arrived = threading.Condition()
        pub.subscribe(self._received_text, "meshtastic.receive.text")
        pub.subscribe(self._received_routing, "meshtastic.receive.routing")
        pub.subscribe(self._connection_lost, "meshtastic.connection.lost")

    # --- connection -----------------------------------------------------------------

    def find_port(self):
        if self._cfg["port"] != "auto":
            return self._cfg["port"]
        # LIBRARY: SerialInterface() with no path exits the whole program when it sees two
        # radios, and does nothing when it sees none. So the port is always chosen here.
        ports = meshtastic.util.findPorts(True)
        if not ports:
            raise RadioError("No Meshtastic radio found on USB. Is it plugged in with a "
                             "data cable, into the Pi's USB port (not PWR)?")
        if len(ports) > 1:
            raise RadioError(f"Several serial devices found ({', '.join(ports)}). "
                             "Set radio.port in config.yaml.")
        return ports[0]

    def open(self):
        """Connect and wait for the radio's settings. Raises RadioError."""
        port = self.find_port()
        log.info("Connecting to radio on %s", port)
        try:
            iface = FastSerialInterface(
                devPath=port,
                noNodes=not self._cfg["load_node_list"],
                timeout=self._cfg["connect_timeout_seconds"],
            )
        except FileNotFoundError:
            raise RadioError(f"{port} does not exist. Is the radio plugged in?") from None
        except PermissionError:
            raise RadioError(f"No permission to open {port}. Is this user in the "
                             "'dialout' group?") from None
        except (Exception, SystemExit) as e:
            raise RadioError(f"Could not connect on {port}: {e or type(e).__name__}") from e
        self._iface = iface
        if not iface.isConnected.is_set():
            self.close()
            raise RadioError("The radio disconnected while starting up.")

    def close(self):
        iface, self._iface = self._iface, None
        if iface is None:
            return
        # LIBRARY: a send waits forever for room in the radio's queue. Clearing the queue
        # status releases it; with the port closed the write then does nothing.
        iface.queueStatus = None
        try:
            iface.close()
        except Exception as e:
            log.debug("Error while closing the radio: %s", e)
            # LIBRARY: if close() fails early, its heartbeat timer keeps running.
            if iface.heartbeatTimer:
                iface.heartbeatTimer.cancel()

    @property
    def connected(self):
        iface = self._iface
        return iface is not None and iface.isConnected.is_set()

    @property
    def library(self):
        """The library's own interface object, for radio_check.py."""
        return self._iface

    @property
    def node_number(self):
        iface = self._iface
        return iface.myInfo.my_node_num if iface and iface.myInfo else None

    @property
    def node_count(self):
        iface = self._iface
        return len(iface.nodesByNum or {}) if iface else 0

    @property
    def channels(self):
        """{number: {'name', 'private'}} for the channels in use, or None if not connected.

        The main channel's name is '' when it uses the default. A channel is private when it has
        its own key; the well-known default key is a single byte.
        """
        iface = self._iface
        if iface is None or not iface.isConnected.is_set() or not iface.localNode.channels:
            return None
        return {c.index: {"name": c.settings.name, "private": len(c.settings.psk) > 1}
                for c in iface.localNode.channels if c.role}

    # --- sending --------------------------------------------------------------------

    def send_text(self, text, node, channel, reply_to=None):
        """Hand one packet to the radio. Success here does NOT mean it was received."""
        iface = self._iface
        if iface is None or not iface.isConnected.is_set():
            raise RadioError("radio not connected")
        packet = iface.sendText(text, destinationId=node, wantAck=True, channelIndex=channel,
                                replyId=reply_to)
        if self._iface is not iface:
            raise RadioError("radio disconnected during send")
        return packet.id

    def wait_for_ack(self, packet_id, node, timeout):
        """'delivered', 'relayed', 'unconfirmed', or the name of a Meshtastic error.

        An acknowledgement only proves delivery when it comes from the recipient. One from
        our own radio means just that some other node was heard relaying the packet.
        """
        deadline = time.monotonic() + timeout
        with self._ack_arrived:
            while True:
                answers = self._acks.get(packet_id, {})
                if answers.get(node) == "NONE":
                    return "delivered"
                if node == BROADCAST and "NONE" in answers.values():
                    return "relayed"            # nobody acknowledges a broadcast directly
                errors = [e for e in answers.values() if e != "NONE"]
                if errors:
                    return errors[0]
                left = deadline - time.monotonic()
                if left <= 0 or not self.connected:
                    return "relayed" if answers else "unconfirmed"
                self._ack_arrived.wait(min(left, 1))

    # --- library callbacks (they run on the library's own thread) -----------------------

    def _received_text(self, packet, interface):
        mine = interface.myInfo.my_node_num if interface.myInfo else None
        sender = (interface.nodesByNum or {}).get(packet.get("from")) or {}
        known_key = (sender.get("user") or {}).get("publicKey", "")
        message = parse_packet(packet, mine, known_key)
        if message:
            self._on_message(message)

    def _received_routing(self, packet, interface):
        data = packet.get("decoded") or {}
        request_id = data.get("requestId")
        if not request_id:
            return
        error = (data.get("routing") or {}).get("errorReason", "NONE")
        with self._ack_arrived:
            self._acks.setdefault(request_id, {})[packet.get("from")] = error
            while len(self._acks) > 100:
                self._acks.popitem(last=False)
            self._ack_arrived.notify_all()

    def _connection_lost(self, interface):
        if interface is self._iface:        # ignore late news about an old connection
            self._on_lost()
