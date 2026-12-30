"""WEATHER, FORECAST and ALERTS, plus ADMIN LOCATION and ADMIN ALERTS."""
import re
import time
from datetime import datetime

from core.basic_commands import format_duration
from core.command_processor import Command
from core.permissions import Role
from core.user_manager import UserError
from services.locations import find_place
from services.sun import sun_times
from services.weather import OLD_OBSERVATION, key_of

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
NO_AREAS = ("No weather areas are set up yet. An admin can send ADMIN LOCATION <ZIP>.\n"
            "You can still send WEATHER and any ZIP code.")


def join(*parts):
    return ", ".join(p for p in parts if p)


class WeatherCommands:
    def __init__(self, processor, admin, weather, cfg, clock=time.time):
        self._processor, self._admin, self._weather = processor, admin, weather
        self._cfg, self._clock = cfg, clock

    def register(self):
        add = self._processor.register
        add(Command("WEATHER", "weather by area or ZIP", self.current, ("W", "WX"),
                    "WEATHER lists the areas; reply with a number.\nWEATHER 10001 looks up any "
                    "US ZIP code.", menu="[W]eather"))
        add(Command("FORECAST", "next 2 days", self.forecast, ("F",),
                    "FORECAST 2 is for area 2, FORECAST 10001 for any ZIP code.\nAdd WEEK for "
                    "7 days.", menu="[F]orecast"))
        add(Command("ALERTS", "weather alerts", self.alerts, ("A", "ALERT"),
                    "ALERTS 1 shows the full text of alert 1.", menu="[A]lerts"))
        self._admin.add_action("LOCATION", Role.ADMIN, self.locations,
                               "LOCATION <ZIP> or REMOVE <ZIP>")
        self._admin.add_action("ALERTS", Role.ADMIN, self.switch_alerts, "ALERTS ON, OFF or TEST")

    # --- choosing a place -----------------------------------------------------------------

    def _answer(self, request, target, command, show):
        """Reply for a watched area, a one-time place, or the list of areas.

        `show(view, reference)` writes the reply; `reference` is how to ask for it again.
        """
        w = self._weather
        places = w.places()
        if not target:
            if not places:
                return NO_AREAS
            if len(places) > 1:
                request.offer(f"{command} ")
                return self._area_list(places, command)
            place = places[0]
        elif re.fullmatch(r"\d{5}(-\d{4})?", target) or "," in target:
            place = find_place(target)
            if key_of(place) not in {key_of(p) for p in places}:
                return lambda: show(w.look_up(place), target)       # needs the internet
        else:
            place = w.find_watched(target)
        if len(places) > 1:
            request.offer(f"{command} ")
        number = [key_of(p) for p in places].index(key_of(place)) + 1
        return show(w.view(place), str(number) if len(places) > 1 else "")

    def _area_list(self, places, command):
        lines, flagged = ["Weather areas:"], False
        for number, (place, name) in enumerate(zip(places, self._weather.short_names(places)), 1):
            view = self._weather.view(place)
            now, detail = view.current, ""
            if now and -600 < self._clock() - now["observed_at"] < OLD_OBSERVATION:
                detail = f" {now['temp_f']:.0f}F"
            if view.alerts:
                detail, flagged = detail + " *", True
            lines.append(f"{number} {name}{detail}")
        if flagged:
            lines.append("* has an alert. Send ALERTS")
        lines.append(f"Send a number, or {command.split()[0]} and any ZIP.")
        return "\n".join(lines)

    # --- users ------------------------------------------------------------------------

    def current(self, request):
        if request.args.upper() == "HELP":
            return "WEATHER - list of areas\nWEATHER 2 - area 2\nWEATHER 10001 - any ZIP\n" \
                   "FORECAST 2 - next 2 days\nFORECAST WEEK 2 - 7 days\nALERTS - warnings"
        return self._answer(request, request.args, "WEATHER", self._show_current)

    def _show_current(self, view, reference):
        now, w = view.current, self._weather
        if not now and not view.forecast:
            return self._nothing_yet("current", view)
        if now:
            lines = [f"{view.name} {w.short_time(now['observed_at'], view.zone)}",
                     *self._conditions(now)]
        else:
            lines = [view.name, "No current reading from a nearby station"]
        lines.append(self._sun(view))
        if view.alerts is None:
            lines.append("Couldn't check for alerts")
        elif view.alerts:
            events = list(dict.fromkeys(a["event"] for a in view.alerts))
            lines.append("ALERT: " + ", ".join(events))
        lines += [self._period(p) for p in view.forecast[:2]]
        if view.forecast and self._is_old_forecast(view.forecast[0]):
            lines.append("The forecast above is old. Newer data isn't available.")
        if view.forecast:
            lines.append(f"More: FORECAST {reference}".rstrip())
        return "\n".join(line for line in lines if line)

    def _conditions(self, now):
        age = self._clock() - now["observed_at"]
        if age > OLD_OBSERVATION:
            yield f"OLD: this is {format_duration(age)} old"
        elif age < -600:
            yield "The BBS clock may be wrong, so check the time above"
        temp, feels = f"{now['temp_f']:.0f}F", now["feels_f"]
        if feels is not None and round(feels) != round(now["temp_f"]):
            temp += f" (feels {feels:.0f}F)"
        yield join(temp, now["conditions"])
        humidity = "" if now["humidity"] is None else f"Humidity {now['humidity']:.0f}%"
        yield join(humidity, self._wind(now))
        if now["rain_in"]:
            yield f"Precip last hour {now['rain_in']:.2f}in"

    def _sun(self, view):
        today = datetime.fromtimestamp(self._clock(), view.zone).date()
        sun = sun_times(view.place["lat"], view.place["lon"], today)
        if not sun:
            return ""
        rise, fall = (datetime.fromtimestamp(t, view.zone).strftime("%I:%M %p").lstrip("0")
                      for t in sun)
        return f"Sun {rise} to {fall}"

    @staticmethod
    def _wind(now):
        speed, angle, gust = now["wind_mph"], now["wind_from"], now["gust_mph"]
        if speed is None:
            return ""
        if round(speed) == 0:
            return "wind calm"
        side = "" if angle is None else COMPASS[round(angle / 45) % 8] + " "
        gusts = f", gusts {gust:.0f}" if gust else ""
        return f"wind {side}{speed:.0f} mph{gusts}"

    def forecast(self, request):
        words = request.args.split()
        week = "WEEK" in (word.upper() for word in words)
        target = " ".join(word for word in words if word.upper() != "WEEK")
        if week:
            return self._answer(request, target, "FORECAST WEEK", self._show_week)
        return self._answer(request, target, "FORECAST", self._show_forecast)

    def _show_forecast(self, view, reference):
        if not view.forecast:
            return self._nothing_yet("forecast", view)
        return "\n".join([self._forecast_title(view), *map(self._period, view.forecast[:4]),
                          f"7 days: FORECAST WEEK {reference}".rstrip()])

    def _show_week(self, view, reference):
        if not view.forecast:
            return self._nothing_yet("forecast", view)
        days, lines = {}, [self._forecast_title(view)]
        for p in view.forecast:                 # a night belongs to the day it starts on
            day = datetime.fromtimestamp(p["starts_at"], view.zone).date()
            days.setdefault(day, []).append(p)
        for day, parts in list(days.items())[:7]:
            temps = "/".join(self._temp(p["temp_f"]) for p in parts if p["temp_f"] is not None)
            rain = max((p["rain_pct"] or 0 for p in parts), default=0)
            lines.append(f"{day.strftime('%a')} {temps}{self._rain(rain)} {parts[0]['summary']}")
        return "\n".join(lines)

    def _is_old_forecast(self, period):
        age = self._clock() - period["fetched_at"]
        return age > max(3 * 3600, 3 * 60 * self._cfg["forecast_minutes"])

    def _forecast_title(self, view):
        first = view.forecast[0]
        title = f"{view.name}, updated {self._weather.short_time(first['fetched_at'], view.zone)}"
        if self._is_old_forecast(first):
            title += f"\nOLD: this is {format_duration(self._clock() - first['fetched_at'])} old"
        return title

    def _period(self, p):
        return f"{self._shorten(p['name'])}: " + join(
            self._temp(p["temp_f"]) + self._rain(p["rain_pct"]), p["summary"], p["wind"])

    @staticmethod
    def _temp(temp):
        return "" if temp is None else f"{temp}F"

    @staticmethod
    def _rain(percent):
        return f" {percent}%" if percent else ""

    @staticmethod
    def _shorten(name):
        for day in ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"):
            name = name.replace(day, day[:3])
        return name.replace("Night", "night")

    def alerts(self, request):
        w, places = self._weather, self._weather.places()
        if not places:
            return NO_AREAS
        if re.fullmatch(r"\d{5}", request.args):
            return f"Send WEATHER {request.args} to see alerts for that ZIP code."
        checks = {key_of(p): w.last_update("alerts", p)[0] for p in places}
        unchecked = [p for p in places if checks[key_of(p)] is None]
        if len(unchecked) == len(places):
            return self._nothing_yet("alerts", w.view(places[0]))
        oldest = min(c for c in checks.values() if c is not None)
        age, zone = self._clock() - oldest, w.zone(places[0])
        warnings = []
        if age > max(1800, 3 * 60 * self._cfg["alert_minutes"]) or age < -600:
            warnings.append(f"CAUTION: last checked {w.short_time(oldest, zone)}. "
                            "Newer alerts may exist.")
        if unchecked:
            warnings.append("Not checked yet: " + ", ".join(w.short_names(unchecked)))

        groups = w.alert_groups()
        if request.args:
            number = request.args if request.args.isascii() and request.args.isdigit() else "0"
            if len(number) > 3 or not 1 <= int(number) <= len(groups):
                return "No such alert. Send ALERTS for the list."
            request.offer("ALERTS ")
            return "\n".join([*warnings, self._full_text(groups[int(number) - 1])])
        if not groups:
            where = w.name(places[0]) if len(places) == 1 else f"the {len(places)} areas"
            if warnings:
                return "\n".join([f"No alerts were active for {where}.", *warnings])
            return f"No active alerts for {where}.\nChecked {w.short_time(oldest, zone)}"
        request.offer("ALERTS ")
        lines = [f"{i} {g.event}\n{w.where_and_when(g)}" for i, g in enumerate(groups, 1)]
        return "\n".join([*lines, *(warnings or ["Send a number for the full text."])])

    def _full_text(self, group):
        """Areas can share one notice or have their own; show each notice once."""
        w = self._weather
        lines = [f"{group.event} ({group.severity})", w.where_and_when(group)]
        notices = {a["id"]: a for a in group.alerts}
        for number, a in enumerate(notices.values(), 1):
            if len(notices) > 1:
                areas = {x["area"] for x in group.alerts if x["id"] == a["id"]}
                names = w.short_names([p for p in w.places() if key_of(p) in areas])
                lines.append(f"-- {', '.join(names)} --")
            lines += [self._unwrap(a["instruction"]), self._unwrap(a["description"])]
        return "\n".join(line for line in lines if line)

    @staticmethod
    def _unwrap(text):
        """The Weather Service breaks lines at 69 letters; join them to save packets."""
        paragraphs = text.replace("\r", "").split("\n\n")
        return "\n".join(" ".join(p.split()) for p in paragraphs if p.strip())

    def _nothing_yet(self, source, view):
        _, error = self._weather.last_update(source, view.place)
        if "doesn't cover" in error:
            return error
        if error:
            return "I don't have that yet: the BBS can't reach the National Weather Service. " \
                   "It will keep trying."
        return f"Still loading the weather for {view.name}. Try again in a minute."

    # --- admins --------------------------------------------------------------------------

    def locations(self, caller, words):
        w = self._weather
        first = words[0].upper() if words else ""
        if first in ("REMOVE", "DELETE", "DEL"):
            if len(words) == 1:
                raise UserError("Use: ADMIN LOCATION REMOVE <ZIP or number>")
            return f"Removed {w.remove_place(' '.join(words[1:]), caller.node)}."
        if first == "ADD":
            words = words[1:]
            if not words:
                raise UserError("Use: ADMIN LOCATION ADD <ZIP>")
        if words:
            name = w.add_place(" ".join(words), caller.node)
            return f"Added {name}. Its weather will load within a minute or two.\n" \
                   f"Areas watched: {len(w.places())}"
        places = w.places()
        lines = [f"{i} {w.name(p)}" for i, p in enumerate(places, 1)] or ["No areas yet."]
        return "\n".join([*lines, "Add: ADMIN LOCATION <ZIP>",
                          *(["Remove: ADMIN LOCATION REMOVE <number>"] if places else [])])

    def _rehearse(self):
        areas = len(self._weather.places())
        if not areas:
            raise UserError("Add an area first: ADMIN LOCATION <ZIP>")
        texts = self._weather.rehearse()
        return "\n\n".join([
            f"Only you get this. {areas} pretend notice{'s' if areas > 1 else ''} made "
            f"{len(texts)} message{'s' if len(texts) != 1 else ''}:", *texts])

    def switch_alerts(self, caller, words):
        choice = words[0].upper() if len(words) == 1 else ""
        if choice == "TEST":
            return self._rehearse()
        if words and choice not in ("ON", "OFF"):
            raise UserError("Use: ADMIN ALERTS ON, OFF or TEST")
        if choice:
            self._weather.set_announcing(choice == "ON", caller.node)
        state = "ON" if self._weather.announcing else "OFF"
        channels = self._weather.channels.alert_channels()
        where = ("channel " if len(channels) == 1 else "channels ") + ", ".join(map(str, channels)) \
            if channels else "no channel! See ADMIN CHANNELS"
        return f"Mesh alerts are {state} ({where}).\nUsers can always send ALERTS."
