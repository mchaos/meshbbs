"""Decides which incoming messages deserve an answer, and queues the answer.

Everything from the mesh is untrusted. Filters run cheapest first, and message text is
never written to the log.
"""
import logging
import queue
import re
import threading
import time
from collections import OrderedDict, deque

from core.channels import DM, OFF
from core.permissions import Role
from core.response_manager import MORE_HINT
from radio.message_queue import BROADCAST, Reply

log = logging.getLogger("meshbbs.messages")

UNKNOWN_LIMIT = 3       # stop answering after this many unrecognised messages in a row
CHANNEL_PER_MINUTE = 10 # answers on any one channel, from everyone together
REMEMBERED_IDS = 300
REMEMBERED_NODES = 500


class RateLimiter:
    """Sliding one-minute window per user."""

    def __init__(self, per_minute, clock=time.monotonic):
        self._limit, self._clock = per_minute, clock
        self._seen = OrderedDict()

    def check(self, node):
        """'ok', 'warn' (first message over the limit), or 'drop'."""
        now = self._clock()
        times, warned = self._seen.pop(node, (deque(), False))
        while times and now - times[0] >= 60:
            times.popleft()
        if len(times) < self._limit:
            times.append(now)
            verdict, warned = "ok", False
        else:
            verdict, warned = ("drop" if warned else "warn"), True
        self._seen[node] = (times, warned)
        while len(self._seen) > REMEMBERED_NODES:
            self._seen.popitem(last=False)
        return verdict


class MessageHandler:
    def __init__(self, processor, users, responses, out_queue, traffic, wall_clock=time.time,
                 lookups=None, channels=None):
        self._processor, self._users = processor, users
        self._responses, self._out = responses, out_queue
        self._lookups = lookups             # None: run slow commands at once
        self._channels = channels           # None: direct messages only
        self._channel_limiter = RateLimiter(CHANNEL_PER_MINUTE)
        self._limiter = RateLimiter(traffic["commands_per_minute"])
        self._max_age = traffic["max_request_age_seconds"]
        self._wall_clock = wall_clock
        self._ids = OrderedDict()
        self._unknown = OrderedDict()
        self._inbox = queue.Queue(maxsize=50)
        self.thread = threading.Thread(target=self._work, name="inbound", daemon=True)

    def start(self):
        self.thread.start()

    def submit(self, message):
        """Called on the radio library's thread, so it must return at once."""
        try:
            self._inbox.put_nowait(message)
        except queue.Full:
            log.warning("Inbox full; dropped a message from !%08x", message.sender)

    def _work(self):
        while True:
            message = self._inbox.get()
            try:
                self.handle(message)
            except Exception:
                log.exception("Could not handle a message from !%08x", message.sender)

    def handle(self, m):
        reason = self._reject_reason(m)
        if reason:
            # Direct messages are worth showing: someone is waiting for an answer.
            log.log(logging.INFO if m.direct else logging.DEBUG,
                    "Ignored message from !%08x: %s", m.sender, reason)
            return
        text = " ".join(m.text.replace("\x00", "").split())
        if not text:
            return
        key = text.upper()
        if not m.direct:
            text = self._channels.command_in(text)
        if self._out.has_reply_for(m.sender, key) or (
                self._lookups and self._lookups.has(m.sender, key)):
            log.info("Ignored repeat from !%08x; its answer is still queued", m.sender)
            return
        caller = self._users.identify(m.sender, m.public_key, m.verified) if m.direct \
            else self._users.on_channel(m.sender)
        if caller.role == Role.BLOCKED:
            log.info("Ignored message from !%08x: blocked", m.sender)
            return
        verdict = self._limiter.check(m.sender)
        if verdict != "ok":
            log.warning("Rate limit reached by !%08x", m.sender)
            if verdict == "warn" and m.direct:
                self._send(m, key, ["Too many commands. Please wait a minute."])
            return
        if caller.user:
            self._note_activity(caller.user, m)

        if self._answers_on_channel(m) and self._channel_limiter.check(m.channel) != "ok":
            log.warning("Too many requests on channel %d; ignored one", m.channel)
            return

        if text.upper().lstrip("/!") == "MORE":
            packets = self._responses.more(self._conversation(m), self._more_hint(m))
            if packets:
                self._send(m, key, packets)
                return

        result = self._processor.run(caller, text, self._conversation(m))
        if result.command is None:
            count = self._unknown.pop(m.sender, 0) + 1
            self._unknown[m.sender] = count
            if len(self._unknown) > REMEMBERED_NODES:
                self._unknown.popitem(last=False)
            if count > UNKNOWN_LIMIT:
                # Two bots answering each other would otherwise never stop.
                log.info("Staying silent to !%08x after repeated unknown messages", m.sender)
                return
        else:
            self._unknown.pop(m.sender, None)
        log.info("!%08x ran %s%s", m.sender, result.command or "(unknown command)",
                 "" if m.direct else f" on channel {m.channel}")
        if result.later is None:
            self._reply(m, key, result.text)
        elif self._lookups is None:
            self._reply(m, key, result.later())
        elif not self._lookups.submit(m.sender, key, result.later,
                                      lambda text: self._reply(m, key, text)):
            self._reply(m, key, "Too many lookups are waiting. Try again in a minute.")

    def _reply(self, m, key, text):
        if self._answers_on_channel(m) and re.search(r"\b(Send|HELP|FORECAST|ALERTS)\b", text):
            text += f"\n(Start with {self._channels.word})"
        self._send(m, key, self._responses.packets(self._conversation(m), text,
                                                   self._more_hint(m)))

    # --- messages on channels ---------------------------------------------------------------

    def _answers_on_channel(self, m):
        return not m.direct and self._channels.listening(m.channel) != DM

    def _conversation(self, m):
        """Lists and held pages belong to one person in one place."""
        return (m.sender, m.channel) if self._answers_on_channel(m) else m.sender

    def _more_hint(self, m):
        return f"\n{self._channels.word} MORE for next" if self._answers_on_channel(m) \
            else MORE_HINT

    def _note_activity(self, user, m):
        try:
            if not user.public_key and m.public_key:
                self._users.pin_key(user, m.public_key)
            self._users.touch(user)
        except Exception:               # e.g. disk full: still answer the user
            log.exception("Could not update the account of !%08x", m.sender)

    def _reject_reason(self, m):
        if not m.direct and not self._is_for_us(m):
            return "not for the BBS"
        if m.reaction:
            return "emoji reaction"
        if m.packet_id:
            if (m.sender, m.packet_id) in self._ids:
                return "duplicate packet"
            self._ids[(m.sender, m.packet_id)] = True
            if len(self._ids) > REMEMBERED_IDS:
                self._ids.popitem(last=False)
        # A radio keeps messages while the BBS is off, then delivers them all at once.
        if m.received_at and self._wall_clock() - m.received_at > self._max_age:
            return "too old"
        return None

    def _is_for_us(self, m):
        return (m.broadcast and self._channels is not None
                and self._channels.listening(m.channel) != OFF
                and self._channels.command_in(m.text) is not None)

    def _send(self, m, key, packets):
        if self._answers_on_channel(m):
            channel = m.channel
            reply = Reply(BROADCAST, channel, packets, key, requester=m.sender,
                          reply_to=m.packet_id or None,
                          wanted=lambda: self._channels.listening(channel) != OFF)
        else:
            reply = Reply(m.sender, m.channel, packets, key)
            if not m.direct:
                reply.on_done = lambda sent: sent or self._could_not_dm(m)
        if not self._out.add(reply):
            log.warning("Reply queue full; dropped a reply to !%08x", m.sender)

    def _could_not_dm(self, m):
        """They asked on a channel and are waiting for a direct message that will not come."""
        if self._channel_limiter.check(m.channel) == "ok":
            self._out.add(Reply(
                BROADCAST, m.channel, ["I couldn't reach you by direct message. Try sending me "
                                       "one first: HELP"],
                requester=m.sender, reply_to=m.packet_id or None))
