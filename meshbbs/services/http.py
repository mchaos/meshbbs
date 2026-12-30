"""Fetches JSON from the internet, with limits so a bad reply cannot hurt the Pi."""
import json

import requests

from core.version import VERSION

MAX_BYTES = 3_000_000
TIMEOUT = (10, 30)              # seconds to connect, seconds between bytes


class FetchError(Exception):
    """`offline` means no reply at all, so asking for something else is pointless."""

    def __init__(self, message, status=None, offline=False):
        super().__init__(message)
        self.status, self.offline = status, offline


class Http:
    def __init__(self, contact=""):
        # The National Weather Service asks every program to identify itself.
        self._headers = {"User-Agent": f"MeshBBS/{VERSION} ({contact or 'Meshtastic BBS'})",
                         "Accept": "application/geo+json, application/json, text/html, */*;q=0.5"}

    def _get(self, url, params):
        try:
            with requests.get(url, params=params, headers=self._headers, timeout=TIMEOUT,
                              stream=True) as reply:
                if reply.status_code != 200:
                    raise FetchError(f"{reply.url} answered {reply.status_code}",
                                     reply.status_code)
                body = bytearray()
                for part in reply.iter_content(65536):
                    body += part
                    if len(body) > MAX_BYTES:
                        raise FetchError(f"{reply.url} sent too much data")
            return bytes(body)
        except OSError as e:             # includes every error from requests
            raise FetchError(f"No answer from {url.split('/')[2]} ({type(e).__name__})",
                             offline=True) from None

    def get_text(self, url):
        return self._get(url, {}).decode("utf-8", errors="replace")

    def get_json(self, url, **params):
        try:
            return json.loads(self._get(url, params))
        except ValueError:
            raise FetchError(f"{url} did not send valid JSON") from None
