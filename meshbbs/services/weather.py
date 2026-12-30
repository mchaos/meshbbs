"""Keeps the local copy of the weather for each watched area, and announces alerts."""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from core.channels import Channels
from core.settings import Settings
from core.user_manager import UserError
from database.database import Database
from radio.message_queue import BROADCAST, Reply
from services.http import FetchError
from services.locations import find_place
from services.nws import NotCovered
from services.updates import last_update, record_update

log = logging.getLogger("meshbbs.weather")

SEVERITIES = ("Unknown", "Minor", "Moderate", "Severe", "Extreme")
OLD_OBSERVATION = 2 * 3600          # stations report hourly
GRID_LIFETIME = 7 * 86400           # the API asks for this to be re-checked now and then
MAX_AREAS = 10
SETTLE = 180                        # wait this long after the last area is added, so that alerts
                                    # for several new areas go out as one message
LOOKUP_LIFETIME = 900               # reuse a one-time lookup for this long
MAX_LOOKUPS = 20


def severity_rank(name):
    return SEVERITIES.index(name) if name in SEVERITIES else 0


def key_of(place):
    return f"{place['lat']},{place['lon']}"


class View:
    """The weather for one place, ready to be shown. From the database or a one-time lookup."""

    def __init__(self, place, name, zone, current, forecast, alerts):
        self.place, self.name, self.zone = place, name, zone
        self.current, self.forecast = current, forecast
        self.alerts = alerts            # None: could not be checked


class AlertGroup:
    """Every alert of one kind, such as all flood warnings, across the watched areas."""

    def __init__(self, event, alerts):
        self.event, self.alerts = event, alerts
        self.severity = max((a["severity"] for a in alerts), key=severity_rank)
        self.pairs = frozenset((a["id"], a["area"]) for a in alerts)

    def order(self):
        return -severity_rank(self.severity), min(a["starts_at"] for a in self.alerts)


class Weather:
    def __init__(self, db, settings, nws, cfg, max_packet_bytes, clock=time.time,
                 channels=None):
        self._db, self._settings, self._nws = db, settings, nws
        self._cfg, self._max_bytes, self._clock = cfg, max_packet_bytes, clock
        self.channels = channels or Channels(settings, cfg["announce_channel"])
        self._queued = {}                   # key: pairs of an announcement waiting to be sent
        self._just_added = {}               # place key: when it was added
        self._lookups = {}                  # place key: (time, View)
        self.on_location_change = lambda: None

    # --- watched areas ------------------------------------------------------------------

    def places(self):
        """[{'name', 'lat', 'lon'}] in the order they were added."""
        saved = self._settings.get("weather.locations")
        if saved is not None:
            return saved
        single = self._settings.get("weather.location")         # from before version 0.5.0
        if single:
            return [single]
        if self._cfg["location"]:
            try:
                return [find_place(self._cfg["location"])]
            except UserError as e:
                log.error("weather.location in config.yaml: %s", e)
        return []

    def add_place(self, text, actor):
        places, place = self.places(), find_place(text)
        if any(key_of(p) == key_of(place) for p in places):
            raise UserError(f"{self.name(place)} is already on the list.")
        if len(places) >= MAX_AREAS:
            raise UserError(f"The limit is {MAX_AREAS} areas. Remove one first.")
        if place["name"] and any(p["name"] == place["name"] for p in places):
            place["name"] += f" {text.strip()[:5]}"             # a town with several ZIP codes
        self._just_added[key_of(place)] = self._clock()
        self._save_places(places + [place], actor, f"added weather area {self.name(place)}")
        return self.name(place)

    def remove_place(self, text, actor):
        place = self.find_watched(text)
        places = [p for p in self.places() if key_of(p) != key_of(place)]
        self._save_places(places, actor, f"removed weather area {self.name(place)}")
        return self.name(place)

    def _save_places(self, places, actor, action):
        self._settings.set("weather.locations", places, actor, action)
        self.on_location_change()

    def find_watched(self, text):
        """A watched area from its number, ZIP code, or part of its name."""
        places, text = self.places(), text.strip()
        if text.isascii() and text.isdigit() and len(text) < 5:
            if 1 <= int(text) <= len(places):
                return places[int(text) - 1]
            raise UserError("No such area. Send WEATHER for the list.")
        if text[:1].isdigit() or text[:1] == "-":
            wanted = key_of(find_place(text))
            found = [p for p in places if key_of(p) == wanted]
        else:
            found = [p for p in places if text and text.lower() in self.name(p).lower()]
        if not found:
            raise UserError(f"{text[:20]} isn't on the list. Send WEATHER to see it.")
        if len(found) > 1:
            raise UserError("Which one? " + "; ".join(self.name(p) for p in found))
        return found[0]

    def _saved_grid(self, place):
        return (self._settings.get("weather.grids") or {}).get(key_of(place)) or {}

    def _grid(self, place):
        grid = self._saved_grid(place)
        if grid and 0 <= self._clock() - grid["saved_at"] < GRID_LIFETIME:
            return grid
        try:
            fresh = self._nws.grid(place["lat"], place["lon"])
        except FetchError:
            if grid:
                return grid             # the old one nearly always still works
            raise
        fresh["saved_at"] = int(self._clock())
        watched = {key_of(p) for p in self.places()}
        if key_of(place) in watched:
            grids = self._settings.get("weather.grids") or {}
            kept = {k: g for k, g in grids.items() if k in watched}
            self._settings.set("weather.grids", {**kept, key_of(place): fresh})
        return fresh

    def name(self, place, grid=None):
        grid = self._saved_grid(place) if grid is None else grid
        return place["name"] or grid.get("near") or key_of(place)

    def short_names(self, places):
        """Town names, without the state when it is the same for all of several."""
        names = [self.name(p) for p in places]
        states = {n.rpartition(", ")[2][:2] for n in names}
        if len({key_of(p) for p in self.places()}) > 1 and len(states) == 1:
            return [n.replace(f", {next(iter(states))}", "") for n in names]
        return names

    def zone(self, place, grid=None):
        name = (self._saved_grid(place) if grid is None else grid).get("timezone")
        try:
            return ZoneInfo(name) if name else None
        except (KeyError, ValueError, OSError):     # unknown zone, or no zone data
            return None                             # the Pi's own time zone

    # --- background jobs. Each raises an exception if any area failed ----------------------

    def _for_each_place(self, source, work):
        failure = None
        for place in self.places():
            problem = ""
            try:
                if getattr(failure, "offline", False):
                    raise failure                   # no internet: don't wait for each area
                work(place)
            except (FetchError, NotCovered) as e:
                failure, problem = failure or e, str(e)
            except Exception as e:
                failure, problem = failure or e, type(e).__name__
            record_update(self._db, f"weather {source} {key_of(place)}", self._clock(), problem)
        if failure:
            raise failure

    def refresh_current(self):
        def work(place):
            best = self._observe(self._grid(place)["stations"])
            with self._db.change() as db:
                db.execute(
                    "INSERT OR REPLACE INTO weather_observations VALUES (:place, :station,"
                    " :observed_at, :fetched_at, :conditions, :temp_f, :feels_f, :humidity,"
                    " :wind_mph, :wind_from, :gust_mph, :rain_in)",
                    {**best, "place": key_of(place), "fetched_at": int(self._clock())})
        self._for_each_place("current", work)

    def _observe(self, stations):
        """The newest reading from the nearest stations."""
        best = None
        for station in stations:
            try:
                seen = self._nws.observation(station)
            except FetchError as e:
                if e.offline:
                    raise
                continue
            if seen and (best is None or seen["observed_at"] > best["observed_at"]):
                best = seen
            if best and self._clock() - best["observed_at"] < OLD_OBSERVATION:
                break
        if best is None:
            raise FetchError("No nearby weather station has a reading")
        return best

    def refresh_forecast(self):
        def work(place):
            periods = self._nws.forecast(self._grid(place)["forecast"])
            with self._db.change() as db:
                db.execute("DELETE FROM weather_forecasts WHERE place = ?", (key_of(place),))
                db.executemany(
                    "INSERT OR REPLACE INTO weather_forecasts VALUES (:place, :starts_at,"
                    " :ends_at, :fetched_at, :name, :daytime, :temp_f, :rain_pct, :wind,"
                    " :summary)",
                    [{**p, "place": key_of(place), "fetched_at": int(self._clock())}
                     for p in periods])
        self._for_each_place("forecast", work)
        self._forget_old_places()

    def _forget_old_places(self):
        keys = [key_of(p) for p in self.places()]
        marks = ",".join("?" * len(keys)) or "''"
        with self._db.change() as db:
            for table in ("weather_observations", "weather_forecasts"):
                db.execute(f"DELETE FROM {table} WHERE place NOT IN ({marks})", keys)

    def refresh_alerts(self):
        def work(place):
            area, now = key_of(place), int(self._clock())
            found = self._nws.alerts(place["lat"], place["lon"])
            with self._db.change() as db:
                db.execute("UPDATE weather_alert_areas SET active = 0 WHERE area = ?", (area,))
                for alert in found:
                    db.execute(
                        "INSERT INTO weather_alerts VALUES (:id, :area, 1, :event, :severity,"
                        " :area_text, :description, :instruction, :starts_at, :ends_at, :now,"
                        " NULL) ON CONFLICT (id) DO UPDATE SET fetched_at = :now,"
                        " ends_at = :ends_at",
                        {**alert, "area": area, "area_text": alert["area"], "now": now})
                    db.execute(
                        "INSERT INTO weather_alert_areas VALUES (?, ?, 1, ?)"
                        " ON CONFLICT (alert_id, area) DO UPDATE SET active = 1",
                        (alert["id"], area, self._already_told(db, alert, area)))
        self._for_each_place("alerts", work)
        with self._db.change() as db:
            old = int(self._clock()) - 7 * 86400
            db.execute("DELETE FROM weather_alert_areas WHERE active = 0 AND alert_id IN"
                       " (SELECT id FROM weather_alerts WHERE fetched_at < ?)", (old,))
            db.execute("DELETE FROM weather_alerts WHERE id NOT IN"
                       " (SELECT alert_id FROM weather_alert_areas)")

    @staticmethod
    def _already_told(db, alert, area):
        """When people were told about this alert under an earlier ID, or None.

        The Weather Service reissues an alert, with a new ID, every few hours. Repeating it
        would only fill the channel, unless it has become more severe.
        """
        for old_id in alert["replaces"]:
            old = db.execute(
                "SELECT a.event, a.severity, t.announced_at FROM weather_alerts a"
                " JOIN weather_alert_areas t ON t.alert_id = a.id WHERE a.id = ? AND t.area = ?",
                (old_id, area)).fetchone()
            if (old and old["announced_at"] and old["event"] == alert["event"]
                    and severity_rank(alert["severity"]) <= severity_rank(old["severity"])):
                return old["announced_at"]
        return None

    # --- reading the local copy ---------------------------------------------------------

    def view(self, place):
        key, now = key_of(place), int(self._clock())
        return View(
            place, self.name(place), self.zone(place),
            self._db.one("SELECT * FROM weather_observations WHERE place = ?", key),
            self._db.all("SELECT * FROM weather_forecasts WHERE place = ? AND ends_at > ?"
                         " ORDER BY starts_at", key, now),
            self._alerts([place]))

    def _alerts(self, places):
        """In effect or coming up. Adds 'area' (a place key) and 'told' to each alert."""
        rows = self._db.all(
            "SELECT a.id, a.event, a.severity, a.description, a.instruction, a.starts_at,"
            " a.ends_at, t.area, t.announced_at AS told FROM weather_alerts a"
            " JOIN weather_alert_areas t ON t.alert_id = a.id"
            " WHERE t.active = 1 AND a.ends_at > ?", int(self._clock()))
        order = {key_of(p): i for i, p in enumerate(places)}
        return sorted((r for r in rows if r["area"] in order),
                      key=lambda r: (order[r["area"]], r["starts_at"], r["id"]))

    def alert_groups(self):
        """One group for each kind of alert, most severe first."""
        return self._group(self._alerts(self.places()))

    @staticmethod
    def _group(alerts):
        events = {}
        for a in alerts:
            events.setdefault(a["event"], []).append(a)
        return sorted((AlertGroup(e, found) for e, found in events.items()),
                      key=AlertGroup.order)

    def last_update(self, source, place):
        """(time of last success or None, last error)."""
        row = last_update(self._db, f"weather {source} {key_of(place)}")
        return row["last_success"], row["last_error"]

    # --- one-time lookups -------------------------------------------------------------------

    def look_up(self, place):
        """Fetch the weather for any place, now. Slow. Raises UserError."""
        key, now = key_of(place), self._clock()
        saved = self._lookups.get(key)
        if saved and 0 <= now - saved[0] < LOOKUP_LIFETIME:
            return saved[1]
        try:
            grid = self._grid(place)
        except NotCovered as e:
            raise UserError(str(e)) from None
        except FetchError:
            raise UserError("I can't reach the National Weather Service right now. "
                            "Try again later.") from None

        def attempt(work, otherwise):
            try:
                return work()
            except FetchError as e:
                log.info("Part of a lookup failed: %s", e)
                return otherwise

        periods = attempt(lambda: self._nws.forecast(grid["forecast"]), [])
        view = View(
            place, self.name(place, grid), self.zone(place, grid),
            attempt(lambda: self._observe(grid["stations"]), None),
            [{**p, "fetched_at": int(now)} for p in periods if p["ends_at"] > now],
            attempt(lambda: [{**a, "area": key} for a in
                             self._nws.alerts(place["lat"], place["lon"])], None))
        if view.current is None and not view.forecast:
            raise UserError("The National Weather Service isn't answering properly. "
                            "Try again later.")
        self._lookups[key] = (now, view)
        while len(self._lookups) > MAX_LOOKUPS:
            del self._lookups[next(iter(self._lookups))]
        return view

    # --- announcing alerts on the channel --------------------------------------------------

    @property
    def announcing(self):
        return self._settings.get("alerts.announce", True)

    def set_announcing(self, on, actor):
        self._settings.set("alerts.announce", on, actor,
                           f"turned alert announcements {'on' if on else 'off'}")
        if on:
            self.on_location_change()       # check now rather than at the next interval

    def announce(self, out_queue):
        """Queue one message for each kind of alert people have not been told about."""
        channels = self.channels.alert_channels()
        if not self.announcing or not channels:
            return
        now = int(self._clock())
        # Skip areas whose last check failed: their alerts may have been cancelled since.
        checked = [p for p in self.places() if self.last_update("alerts", p) != (None, "")
                   and not self.last_update("alerts", p)[1]]
        alerts = self._alerts(checked)
        waiting = frozenset().union(*self._queued.values())
        new = [a for a in alerts if not a["told"] and (a["id"], a["area"]) not in waiting
               and (a["severity"] == "Extreme" or not self._settling(a["area"]))]
        told_events = {a["event"] for a in alerts if a["told"]}
        recent = len(self._queued) + self._db.one(
            "SELECT count(DISTINCT announced_at) AS n FROM weather_alert_areas"
            " WHERE announced_at > ?", now - 3600)["n"]
        chosen = []
        for group in self._group(new):      # most severe first, in case of the hourly limit
            if (recent >= self._cfg["max_announcements_per_hour"]
                    and group.severity != "Extreme"):
                log.warning("Hourly limit reached; holding back %s", group.event)
                continue
            recent += 1
            chosen.append(group)
        for group in reversed(chosen):      # each goes to the front, so the worst goes last
            key = "|".join(sorted(f"{i} {area}" for i, area in group.pairs))
            self._queued[key] = group.pairs
            last_end = max(a["ends_at"] for a in group.alerts)
            text = self.announcement(group, group.event in told_events)
            results = []                    # one True or False for each channel
            for channel in reversed(channels):
                out_queue.add(Reply(
                    BROADCAST, channel, [text], key=key, urgent=True,
                    expires_in=max(60, last_end - now),
                    wanted=lambda g=group, c=channel: self._still_wanted(g, c),
                    on_done=lambda sent, k=key, g=group, r=results: self._announced(
                        sent, k, g, r, len(channels))))

    def rehearse(self):
        """The messages that would go out if every area got its own notice of one kind.

        Runs the real check and announcement code on a throwaway database, with a pretend
        Weather Service. Nothing is sent, and the real alerts are not touched.
        """
        db = Database(":memory:")
        try:
            settings = Settings(db, self._clock)
            settings.set("weather.locations", self.places())
            settings.set("weather.grids", self._settings.get("weather.grids") or {})
            copy = Weather(db, settings, _PretendNws(self._clock), self._cfg, self._max_bytes,
                           self._clock)
            sent = _Collector()
            copy.refresh_alerts()
            copy.announce(sent)
            return sent.texts
        finally:
            db.close()

    def _settling(self, area):
        """True for a new area while the admin may still be adding more."""
        if area not in self._just_added:
            return False
        if 0 <= self._clock() - max(self._just_added.values()) < SETTLE:
            return True
        self._just_added.clear()
        return False

    def _still_wanted(self, group, channel):
        return self.announcing and channel in self.channels.alert_channels() and any(
            (a["id"], a["area"]) in group.pairs for a in self._alerts(self.places()))

    def _announced(self, sent, key, group, results, channel_count):
        results.append(sent)
        if len(results) < channel_count:
            return
        if any(results):
            with self._db.change() as db:
                db.executemany("UPDATE weather_alert_areas SET announced_at = ?"
                               " WHERE alert_id = ? AND area = ?",
                               [(int(self._clock()), i, area) for i, area in group.pairs])
            log.info("Announced %s for %d area(s) on %d channel(s)", group.event,
                     len({a["area"] for a in group.alerts}), sum(results))
        self._queued.pop(key, None)         # if it was not sent, the next check tries again

    def announcement(self, group, more_areas=False):
        """One packet: what, where, when, and a line of advice if a whole sentence fits.

        `more_areas` means people already know about this kind of alert in other areas.
        """
        title = f"NWS ALERT: {group.event}" + (" - MORE AREAS" if more_areas else "")
        ending = "\nDM me ALERTS for details."
        room = self._max_bytes - len((title + ending).encode()) - 1
        text = f"{title}\n{self.where_and_when(group, room)}"
        for alert in group.alerts:
            advice = " ".join(alert["instruction"].split()).split(". ")[0].rstrip(".")
            if advice and len(f"{text}\n{advice}.{ending}".encode()) <= self._max_bytes:
                text += f"\n{advice}."
                break
        return text + ending

    def where_and_when(self, group, room=10_000):
        """Areas and times, shortened to fit in `room` bytes. Areas with the same times share
        a line."""
        places = {key_of(p): p for p in self.places()}
        times = {}
        for a in group.alerts:
            place = places.get(a["area"])
            if place is None:                       # removed a moment ago
                continue
            areas = times.setdefault(self.period(a, self.zone(place)), [])
            if place not in areas:
                areas.append(place)
        for limit in range(len(places), 0, -1):
            lines = []
            for period, areas in times.items():
                names = self.short_names(areas)
                more = f" and {len(names) - limit} more" if len(names) > limit else ""
                where = ", ".join(names[:limit]) + more
                lines.append(f"{where}\n{period}" if len(times) == 1 else f"{where}: {period}")
            text = "\n".join(lines)
            if len(text.encode()) <= room:
                return text
        return f"{len({a['area'] for a in group.alerts})} areas, times vary"

    # --- times --------------------------------------------------------------------------------

    def period(self, alert, zone):
        ends = self.short_time(alert["ends_at"], zone)
        if alert["starts_at"] <= self._clock():
            return f"Now until {ends}"
        return f"{self.short_time(alert['starts_at'], zone)} to {ends}"

    def short_time(self, timestamp, zone=None):
        """'7:15 PM' today, 'Mon 7:15 PM' on other days."""
        moment = datetime.fromtimestamp(timestamp, zone)
        today = datetime.fromtimestamp(self._clock(), zone)
        text = moment.strftime("%I:%M %p").lstrip("0").replace(":00 ", " ")
        return text if moment.date() == today.date() else f"{moment.strftime('%a')} {text}"


class _PretendNws:
    """For rehearse(): gives each area a separate notice of the same kind."""

    def __init__(self, clock):
        self._now = int(clock())

    def alerts(self, lat, lon):
        return [{"id": f"test {lat},{lon}", "event": "TEST ONLY, NOT REAL", "severity": "Severe",
                 "area": "", "description": "", "instruction": "No action is needed.",
                 "starts_at": self._now, "ends_at": self._now + 3600, "replaces": []}]


class _Collector:
    """For rehearse(): stands in for the queue of outgoing messages."""

    def __init__(self):
        self.texts = []

    def add(self, reply):
        self.texts += reply.packets
        return True
