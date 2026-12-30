"""Splits replies into LoRa-sized packets and holds back long ones behind MORE."""
import threading
import time

MORE_HINT = "\nMORE for next"
_NUMBER_ROOM = len(" (10/10)")


def split_text(text, limit):
    """Split text into pieces of at most `limit` UTF-8 bytes.

    Breaks at line ends where possible, then at spaces, and never inside a character.
    """
    pieces, current = [], ""
    for line in text.strip().split("\n"):
        joined = f"{current}\n{line}" if current else line
        if len(joined.encode()) <= limit:
            current = joined
            continue
        if current.strip():
            pieces.append(current.strip())
        while len(line.encode()) > limit:
            head = line.encode()[:limit].decode(errors="ignore")
            space = head.rfind(" ")
            if space > 0:
                head = head[:space]
            pieces.append(head.strip())
            line = line[len(head):].lstrip()
        current = line
    if current.strip():
        pieces.append(current.strip())
    return pieces


class ResponseManager:
    """Turns reply text into packets, and remembers each user's unsent pages."""

    def __init__(self, max_bytes, packets_per_reply, timeout, clock=time.monotonic):
        self._max = max_bytes
        self._per_reply = packets_per_reply
        self._timeout = timeout
        self._clock = clock
        self._lock = threading.Lock()
        self._held = {}  # conversation: (expiry time, remaining pieces)

    def packets(self, node, text, hint=MORE_HINT):
        """Packets for a new reply. Replaces anything held for this user."""
        with self._lock:
            return self._new(node, text, hint)

    def _new(self, node, text, hint):
        self._held.pop(node, None)
        if len(text.strip().encode()) <= self._max:
            return [text.strip()]
        return self._page(node, split_text(text, self._max - _NUMBER_ROOM - len(hint)),
                          hint)

    def more(self, node, hint=MORE_HINT):
        """The next page for this user, or None if there is nothing left."""
        with self._lock:
            self._forget_expired()
            held = self._held.pop(node, None)
            return self._page(node, held[1], hint) if held else None

    def _page(self, node, pieces, hint):
        page, rest = pieces[:self._per_reply], pieces[self._per_reply:]
        if len(page) > 1:
            page = [f"{p} ({i}/{len(page)})" for i, p in enumerate(page, 1)]
        if rest:
            self._forget_expired()
            self._held[node] = (self._clock() + self._timeout, rest)
            page[-1] += hint
        return page

    def _forget_expired(self):
        now = self._clock()
        self._held = {n: h for n, h in self._held.items() if h[0] > now}
