"""Keeps the local copy of park notices, and answers questions about it."""
import logging
import re
import time
from urllib.parse import urlsplit

from services.http import FetchError
from services.park_sources import read_feed, read_ny_page
from services.updates import last_update, record_update

log = logging.getLogger("meshbbs.parks")

REGIONAL = 0                    # park_id for news that belongs to no listed park
STAFF = "staff"
SITE_GAP = 310                  # parks.ny.gov's robots.txt asks for 300 seconds between pages
RETRY = 1800
NY_SOURCE = "NY State Parks"


class Parks:
    def __init__(self, db, http, cfg, listed, clock=time.time):
        """`listed` comes from load_parks_file()."""
        self._db, self._http, self._cfg, self._clock = db, http, cfg, clock
        self._listed = listed
        self._failing = set()

    def sync(self):
        """Make the database match parks.yaml."""
        names = [p["name"] for p in self._listed["parks"]]
        with self._db.change() as db:
            for row in db.execute("SELECT id, name FROM parks").fetchall():
                if row["name"] not in names:
                    db.execute("DELETE FROM park_announcements WHERE park_id = ?", (row["id"],))
                    db.execute("DELETE FROM parks WHERE id = ?", (row["id"],))
            for position, p in enumerate(self._listed["parks"], 1):
                db.execute("INSERT INTO parks (name, short, state, phone, page, position)"
                           " VALUES (:name, :short, :state, :phone, :page, :position)"
                           " ON CONFLICT (name) DO UPDATE SET short = :short, state = :state,"
                           " phone = :phone, page = :page, position = :position",
                           {**p, "position": position})
            kept = [f["name"] for f in self._listed["feeds"]] + [STAFF, NY_SOURCE]
            marks = ",".join("?" * len(kept))
            db.execute(f"DELETE FROM park_announcements WHERE source NOT IN ({marks})", kept)
            db.execute("DELETE FROM park_announcements WHERE source = ? AND park_id IN"
                       " (SELECT id FROM parks WHERE page = '')", (NY_SOURCE,))

    # --- fetching ---------------------------------------------------------------------

    def _sources(self):
        """[(key, url, function that fetches and saves it)]"""
        sources = [(f"feed {f['name']}", f["url"], lambda f=f: self._load_feed(f))
                   for f in self._listed["feeds"]]
        for park in self.parks():
            if park["page"]:
                sources.append((f"page {park['page']}", park["page"],
                                lambda p=park: self._load_page(p)))
        return sources

    def refresh_next(self):
        """Fetch at most one source: the one that has waited longest, if any is due.

        Called every minute. Never asks the same website twice within SITE_GAP seconds, even
        after a restart, because attempts are kept in the database.
        """
        now, waiting, site_used = self._clock(), [], {}
        for key, url, load in self._sources():
            seen = last_update(self._db, key)
            attempt = seen["last_attempt"]
            if attempt is None or attempt > now:            # never, or the clock went back
                age = float("inf")
            else:
                age = now - attempt
            site = urlsplit(url).netloc
            site_used[site] = min(age, site_used.get(site, float("inf")))
            pause = RETRY if seen["last_error"] else self._cfg["check_hours"] * 3600
            if age >= pause:
                waiting.append((age, key, site, load))
        for age, key, site, load in sorted(waiting, key=lambda w: -w[0]):
            if site_used[site] >= SITE_GAP:
                self._run(key, load)
                return

    def _run(self, key, load):
        """Fetch one source. Returns a description of the problem, or ''."""
        problem = ""
        try:
            load()
        except FetchError as e:
            problem = str(e)
        except Exception as e:
            log.exception("Could not read %s", key)
            problem = type(e).__name__
        record_update(self._db, key, self._clock(), problem)
        if problem and key not in self._failing:
            log.warning("%s failed: %s. Will keep trying.", key, problem)
            self._failing.add(key)
        elif not problem and key in self._failing:
            log.info("%s is working again", key)
            self._failing.discard(key)
        return problem

    def try_each_kind(self):
        """For --check-parks: every feed, and one park page. Returns the problems."""
        sources, problems, page_done = self._sources(), [], False
        for key, _, load in reversed(sources):
            if key.startswith("page "):
                if page_done:
                    continue
                page_done = True
            problem = self._run(key, load)
            if problem:
                problems.append(f"{key}: {problem}")
        return problems

    def _load_page(self, park):
        notices = read_ny_page(self._http.get_text(park["page"]), park["page"])
        self._save(NY_SOURCE, [(park["id"], n) for n in notices], park["id"])

    def _load_feed(self, feed):
        items = read_feed(self._http.get_text(feed["url"]), feed["url"])
        ids = {p["name"]: p["id"] for p in self.parks()}
        found = []
        for item in items:
            homes = [ids[p["name"]] for p in self._listed["parks"]
                     if any(w in item["match"] for w in p["keywords"])]
            found += [(home, item) for home in homes or [REGIONAL]]
        self._save(feed["name"], found)

    def _save(self, source, found, only_park=None):
        """Replace what this source said before. Unchanged notices keep their first_seen."""
        with self._db.change() as db:
            where, values = "source = ?", [source]
            if only_park is not None:
                where, values = where + " AND park_id = ?", values + [only_park]
            old = db.execute(f"SELECT id, park_id, source_id FROM park_announcements WHERE {where}",
                             values).fetchall()
            current = {(park, n["id"]) for park, n in found}
            for row in old:
                if (row["park_id"], row["source_id"]) not in current:
                    db.execute("DELETE FROM park_announcements WHERE id = ?", (row["id"],))
            for park, n in found:
                db.execute(
                    "INSERT INTO park_announcements (park_id, source, source_id, source_url,"
                    " title, body, posted_at, first_seen) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                    " ON CONFLICT (park_id, source, source_id) DO UPDATE SET"
                    " source_url = excluded.source_url, title = excluded.title,"
                    " body = excluded.body, posted_at = excluded.posted_at",
                    (park, source, n["id"], n["url"], n["title"], n["body"], n["posted_at"],
                     int(self._clock())))

    # --- notes from staff -----------------------------------------------------------------

    def add_note(self, park_id, author, text):
        now = int(self._clock())
        with self._db.change() as db:
            db.execute("INSERT INTO park_announcements (park_id, source, source_id, source_url,"
                       " title, body, posted_at, first_seen) VALUES (?, ?, ?, '', ?, ?, ?, ?)",
                       (park_id, STAFF, f"{now}-{time.monotonic_ns()}", f"Note from {author}",
                        text, now, now))

    def clear_notes(self, park_id):
        with self._db.change() as db:
            return db.execute("DELETE FROM park_announcements WHERE park_id = ? AND source = ?",
                              (park_id, STAFF)).rowcount

    # --- reading --------------------------------------------------------------------------

    def parks(self):
        return self._db.all("SELECT * FROM parks ORDER BY position")

    def with_news(self):
        return [p for p in self.parks() if self.notices(p["id"])]

    def notices(self, park_id=None):
        """Newest first. Notes from staff disappear after `note_days`."""
        rows = self._db.all("SELECT * FROM park_announcements"
                            " ORDER BY posted_at IS NULL, posted_at DESC, id")
        oldest = self._clock() - self._cfg["note_days"] * 86400
        return [r for r in rows if (park_id is None or r["park_id"] == park_id)
                and (r["source"] != STAFF or r["posted_at"] > oldest)]

    def search(self, text):
        """Notices containing every word. CLOSURES also finds 'closed' and 'closing'."""
        words = [re.sub(r"(ures?|ed|ing|s)$", "", w) or w
                 for w in re.findall(r"[a-z0-9]{3,}", text.lower())]
        names = {p["id"]: p["name"] for p in self.parks()}
        if not words:
            return []
        return [n for n in self.notices() if all(
            w in f"{names.get(n['park_id'], '')} {n['title']} {n['body']}".lower()
            for w in words)]

    def checked(self, park):
        """When this park's page last loaded, or the feeds if it has no page. None: never."""
        if park is not None and park["page"]:
            keys = [f"page {park['page']}"]
        else:
            keys = [f"feed {f['name']}" for f in self._listed["feeds"]]
        times = [last_update(self._db, k)["last_success"] for k in keys]
        return min(times) if times and None not in times else None

    def is_late(self, checked):
        age = self._clock() - checked
        return age > max(86400, 3 * 3600 * self._cfg["check_hours"]) or age < -600
