"""Runs commands that must wait for the internet, so nobody else has to wait for them."""
import logging
import queue
import threading

log = logging.getLogger("meshbbs.lookups")


class Lookups:
    def __init__(self, limit=5):
        self._jobs = queue.Queue(maxsize=limit)
        self._pending = set()
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._work, name="lookups", daemon=True)

    def start(self):
        self.thread.start()

    def submit(self, node, key, work, done):
        """Later, call done(work()). False when too many are already waiting."""
        with self._lock:
            try:
                self._jobs.put_nowait((node, key, work, done))
            except queue.Full:
                return False
            self._pending.add((node, key))
            return True

    def has(self, node, key):
        with self._lock:
            return (node, key) in self._pending

    def _work(self):
        while True:
            node, key, work, done = self._jobs.get()
            try:
                done(work())
            except Exception:
                log.exception("A lookup for !%08x failed", node)
            finally:
                with self._lock:
                    self._pending.discard((node, key))
