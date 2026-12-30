"""Reads parks.yaml, New York State Parks pages, and RSS feeds."""
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser

import yaml

from core.config import ConfigError
from services.http import FetchError

NY_PAGE = "https://parks.ny.gov/"
MAX_BODY = 1500
CONTENT = "{http://purl.org/rss/1.0/modules/content/}encoded"


# --- parks.yaml --------------------------------------------------------------------------

def load_parks_file(path):
    """{'parks': [...], 'feeds': [...]}, checked. Raises ConfigError."""
    try:
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as e:
        raise ConfigError(f"Cannot read {path}: {e}") from None
    if not isinstance(data, dict) or set(data) - {"parks", "feeds"}:
        raise ConfigError(f"{path} should contain only 'parks' and 'feeds'.")
    parks = [_check_park(p, path) for p in _entries(data, "parks", path)]
    names = [p["name"].lower() for p in parks]
    if len(set(names)) != len(names):
        raise ConfigError(f"{path}: two parks have the same name.")
    feeds = [_check(f, {"name", "url"}, {"name", "url"}, "feed", path)
             for f in _entries(data, "feeds", path)]
    if any(not f["url"].startswith(("https://", "http://")) for f in feeds):
        raise ConfigError(f"{path}: a feed url must start with https://")
    if len({f["name"] for f in feeds}) != len(feeds):
        raise ConfigError(f"{path}: two feeds have the same name.")
    return {"parks": parks, "feeds": feeds}


def _entries(data, key, path):
    entries = data.get(key) or []
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ConfigError(f"{path}: '{key}' should be a list. See parks.example.yaml.")
    return entries


def _check(entry, required, allowed, what, path):
    label = entry.get("name", "(no name)")
    for key in required - set(entry):
        raise ConfigError(f"{path}: {what} '{label}' needs '{key}'.")
    for key in set(entry) - allowed:
        raise ConfigError(f"{path}: {what} '{label}' has an unknown setting '{key}'.")
    for key, value in entry.items():
        if key != "keywords" and (not isinstance(value, str) or not value.strip()):
            raise ConfigError(f'{path}: {what} \'{label}\': put quotes around {key}.')
    return entry


def _check_park(entry, path):
    _check(entry, {"name"}, {"name", "short", "state", "phone", "page", "keywords"}, "park", path)
    words = entry.get("keywords", [])
    if not isinstance(words, list) or not all(isinstance(w, str) and w.strip() for w in words):
        raise ConfigError(f"{path}: '{entry['name']}': keywords should look like [One, Two].")
    page = entry.get("page", "")
    if page and not page.startswith(NY_PAGE):
        raise ConfigError(f"{path}: '{entry['name']}': only pages on {NY_PAGE} can be read. "
                          "Remove 'page', or use a feed.")
    return {"name": entry["name"].strip(), "short": entry.get("short", entry["name"]).strip(),
            "state": entry.get("state", ""), "phone": entry.get("phone", ""), "page": page,
            "keywords": [w.lower() for w in words]}


# --- turning web text into plain text --------------------------------------------------------

class _Text(HTMLParser):
    SKIP = {"script", "style", "svg", "button", "figure"}
    BREAK = {"p", "br", "li", "ul", "ol", "div", "h1", "h2", "h3", "h4", "tr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self._skipping = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skipping += 1
        elif tag in self.BREAK:
            self.parts.append("\n- " if tag == "li" else "\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self._skipping = max(0, self._skipping - 1)
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skipping:
            self.parts.append(re.sub(r"\s+", " ", data))


def plain_text(html):
    parser = _Text()
    parser.feed(html)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    text = "\n".join(line for line in lines if line and line != "-")
    return "".join(c for c in text if c.isprintable() or c == "\n")


def shorten(text, limit=MAX_BODY):
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0] + " [cut short]"


# --- sources. Both return [{'id', 'url', 'title', 'body', 'posted_at', 'match'}] ---------------

def read_ny_page(html, url):
    """Notices at the top of a New York State Parks page.

    A page we do not recognise is an error. Otherwise a redesigned or blocked page would look
    the same as "no closures".
    """
    if "c-article--location" not in html:
        raise FetchError(f"{url} is not laid out as expected")
    notices = []
    for section in re.finditer(
            r'<section\b([^>]*\bclass="(?:[^"]*\s)?c-alert(?:\s[^"]*)?"[^>]*)>(.*?)</section>',
            html, re.S):
        attributes, inside = section.groups()
        title = re.search(r'<h2[^>]*c-alert__title[^>]*>(.*?)</h2>', inside, re.S)
        body = re.search(r'<div[^>]*c-alert__message[^>]*>(.*?)<div[^>]*c-alert__date', inside,
                         re.S)
        posted = re.search(r'<time[^>]*datetime="([^"]+)"', inside)
        if not title or not body:
            raise FetchError(f"{url} has a notice that is not laid out as expected")
        name = plain_text(title[1])
        text = plain_text(body[1])
        if text.lower().startswith(name.lower() + "\n"):
            text = text[len(name) + 1:]
        identity = re.search(r'\bid="([^"-]+)', attributes)
        notices.append({"id": identity[1] if identity else name, "url": url, "title": name,
                        "body": shorten(text), "match": "",
                        "posted_at": _iso_time(posted[1]) if posted else None})
    return notices


def _iso_time(text):
    try:
        return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def read_feed(xml, url):
    """Items in an RSS feed."""
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml:     # never needed, and can hide an attack
        raise FetchError(f"{url} is not a plain RSS feed")
    try:
        channel = ET.fromstring(xml.strip().encode()).find("channel")
    except ET.ParseError:
        channel = None
    if channel is None:
        raise FetchError(f"{url} did not send an RSS feed")
    items = []
    for item in channel.findall("item"):
        title = plain_text(item.findtext("title") or "")
        if not title:
            continue
        link = (item.findtext("link") or "").strip()
        body = plain_text(item.findtext(CONTENT) or item.findtext("description") or "")
        body = re.sub(r"\n?The post .* appeared first on .*\Z", "", body, flags=re.S)
        tags = " ".join(c.text or "" for c in item.findall("category"))
        try:
            posted = int(parsedate_to_datetime(item.findtext("pubDate")).timestamp())
        except (TypeError, ValueError, AttributeError):
            posted = None
        items.append({"id": (item.findtext("guid") or link or title).strip(), "url": link,
                      "title": title, "body": shorten(body), "posted_at": posted,
                      "match": f"{title}\n{tags}\n{body[:300]}".lower()})
    return items
