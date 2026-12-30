"""Sends replies one packet at a time, slowly enough for the mesh to cope."""
import logging
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, List, Optional

log = logging.getLogger("meshbbs.queue")


BROADCAST = 0xFFFFFFFF          # "everyone on the channel"


@dataclass
class Reply:
    node: int
    channel: int
    packets: List[str]
    key: str = ""                 # the request, used to spot repeats
    created: float = field(default_factory=time.monotonic)
    requester: Optional[int] = None                 # who asked, when `node` is a channel
    reply_to: Optional[int] = None                  # message ID that this answers
    urgent: bool = False                            # goes ahead of ordinary replies
    expires_in: Optional[float] = None              # seconds; None means the usual limit
    wanted: Callable[[], bool] = lambda: True       # asked again just before sending
    on_done: Callable[[bool], None] = lambda sent: None


class OutboundQueue:
    """First in, first out. Each packet waits for its confirmation or a timeout, so
    packets arrive in order and one person's long reply cannot flood the channel."""

    def __init__(self, link, traffic, stop):
        self._link, self._stop = link, stop
        self._delay = traffic["packet_delay_seconds"]
        self._ack_timeout = traffic["ack_timeout_seconds"]
        self._expiry = traffic["reply_expiry_seconds"]
        self._max = traffic["max_queued_replies"]
        self._items = deque()
        self._active = None
        self._wake = threading.Condition()
        self._sent = self._confirmed = 0
        self.thread = threading.Thread(target=self._work, name="outbound", daemon=True)

    def start(self):
        self.thread.start()

    def add(self, reply):
        with self._wake:
            if reply.urgent:
                self._items.appendleft(reply)
            elif len(self._items) >= self._max:
                return False
            else:
                self._items.append(reply)
            self._wake.notify()
            return True

    def has_reply_for(self, node, key):
        with self._wake:
            waiting = list(self._items) + ([self._active] if self._active else [])
        return any((r.requester or r.node) == node and r.key == key for r in waiting)

    def status(self):
        with self._wake:
            return {"waiting": len(self._items), "sent": self._sent,
                    "confirmed": self._confirmed}

    def _work(self):
        while not self._stop.is_set():
            with self._wake:
                if not self._items:
                    self._wake.wait(1)
                    continue
                self._active = self._items.popleft()
            sent = False
            try:
                sent = self._deliver(self._active)
                self._active.on_done(sent)
            except Exception:
                log.exception("Could not deliver a reply to !%08x", self._active.node)
            finally:
                with self._wake:
                    self._active = None

    def _deliver(self, reply):
        """True once every packet was transmitted. That does not prove anyone received it."""
        total = len(reply.packets)
        for number, text in enumerate(reply.packets, 1):
            packet_id = self._send(reply, text)
            if packet_id is None:
                return False
            self._sent += 1
            outcome = self._link.wait_for_ack(packet_id, reply.node, self._ack_timeout)
            if outcome == "delivered":
                self._confirmed += 1
                log.info("Packet %d/%d to !%08x confirmed", number, total, reply.node)
            elif outcome in ("relayed", "unconfirmed"):
                log.info("Packet %d/%d to !%08x sent, delivery not confirmed (%s)",
                         number, total, reply.node, outcome)
            elif reply.node == BROADCAST:
                log.warning("Channel message sent, but no other node was heard repeating it (%s)",
                            outcome)
            else:
                log.warning("Packet %d/%d to !%08x failed: %s; dropping the rest",
                            number, total, reply.node, outcome)
                self._stop.wait(self._delay)
                return False
            self._stop.wait(self._delay)
        return True

    def _send(self, reply, text):
        """Returns the packet id, or None if the reply expired or the BBS is stopping."""
        limit = self._expiry if reply.expires_in is None else reply.expires_in
        while not self._stop.is_set():
            if not reply.wanted():
                log.info("Dropped a message that is no longer needed")
                return None
            if time.monotonic() - reply.created > limit:
                log.warning("Reply to !%08x expired before it could be sent", reply.node)
                return None
            if self._link.connected:
                try:
                    return self._link.send_text(text, reply.node, reply.channel,
                                                reply.reply_to)
                except Exception as e:
                    log.warning("Send failed, will retry: %s", e)
            self._stop.wait(1)
        return None
