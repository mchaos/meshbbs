"""Runs background jobs one at a time, and retries sooner when one fails."""
import logging
import threading
import time

log = logging.getLogger("meshbbs.scheduler")

FIRST_RETRY = 60


class Job:
    def __init__(self, name, seconds, run):
        self.name, self.seconds, self.run = name, seconds, run
        self.due, self.failures = 0.0, 0


class Scheduler:
    def __init__(self, stop, clock=time.monotonic):
        self._stop, self._clock = stop, clock
        self._jobs = []
        self._wake = threading.Event()
        self.thread = threading.Thread(target=self._work, name="scheduler", daemon=True)

    def add(self, name, seconds, run):
        """`run` raises an exception to say it failed."""
        self._jobs.append(Job(name, seconds, run))

    def start(self):
        self.thread.start()

    def run_now(self, *names):
        """Make these jobs due at once, for example after a settings change."""
        for job in self._jobs:
            if job.name in names:
                job.due = 0.0
        self._wake.set()

    def run_due(self):
        for job in self._jobs:
            if self._stop.is_set() or job.due > self._clock():
                continue
            job.due = self._clock() + job.seconds       # set first, so run_now() can override
            try:
                job.run()
            except Exception as e:
                job.failures += 1
                wait = min(job.seconds, FIRST_RETRY * 2 ** min(job.failures - 1, 10))
                job.due = min(job.due, self._clock() + wait)
                if job.failures == 1:
                    log.warning("%s failed: %s. Will keep trying.", job.name, e)
                else:
                    log.debug("%s failed again (%d): %s", job.name, job.failures, e)
            else:
                if job.failures:
                    log.info("%s is working again", job.name)
                job.failures = 0

    def _work(self):
        while not self._stop.is_set():
            self._wake.clear()
            self.run_due()
            self._wake.wait(1)
