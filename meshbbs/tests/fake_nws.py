"""Answers like api.weather.gov, using recorded replies moved to a chosen time and place."""
import copy
import json
import os
from datetime import datetime, timedelta, timezone

from services.http import FetchError

FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nws")


def recorded(name):
    with open(os.path.join(FOLDER, name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def iso(timestamp):
    return datetime.fromtimestamp(timestamp, timezone(timedelta(hours=-5))).isoformat()


class FakeNws:
    """Use as the `http` of WeatherService."""

    def __init__(self, now):
        self.now, self.online, self.covered = now, True, True
        self.alerts, self.asked = [], []
        self.alerts_at = {}             # "lat,lon": alerts there, instead of self.alerts
        self.observation = recorded("stations_observations_latest")
        self.observation["properties"]["timestamp"] = iso(now - 600)
        self.forecast = recorded("gridpoints_forecast_us")
        base = self.forecast["properties"]["periods"][0]
        self.forecast["properties"]["periods"] = []
        for i in range(14):
            p = copy.deepcopy(base)
            day = i % 2 == 0
            start = now - 3600 + i * 43200
            name = datetime.fromtimestamp(start, timezone(timedelta(hours=-5))).strftime("%A")
            p.update(name=name + ("" if day else " Night"), isDaytime=day,
                     startTime=iso(start), endTime=iso(start + 43200), temperature=40 - i)
            self.forecast["properties"]["periods"].append(p)

    def add_alert(self, id, event="Winter Storm Warning", severity="Severe", replaces=(),
                  starts=3600, ends=86400, at=None, **changes):
        p = copy.deepcopy(recorded("alerts_active_zone")["features"][0]["properties"])
        p.update(id=id, event=event, severity=severity, onset=iso(self.now + starts),
                 ends=iso(self.now + ends), expires=iso(self.now + ends - 60),
                 messageType="Update" if replaces else "Alert",
                 references=[{"identifier": r} for r in replaces],
                 instruction="Travel only in an emergency. Keep a flashlight in your vehicle.")
        p.update(changes)
        targets = [self.alerts_at.setdefault(x, []) for x in at] if at else [self.alerts]
        for target in targets:
            target.append({"properties": p})

    def answer(self, path):
        """The JSON for a path, or a status number."""
        if "/points/" in path:
            if not self.covered:
                return 404
            return recorded("points")
        if path.endswith("/stations"):
            return recorded("gridpoints_stations")
        if "/observations/latest" in path:
            return self.observation
        if path.endswith("/forecast"):
            return self.forecast
        if "/alerts/active" in path:
            return {"type": "FeatureCollection", "features": self.alerts}
        return 404

    def get_json(self, url, **params):
        self.asked.append((url, params))
        if not self.online:
            raise FetchError("No answer from api.weather.gov (ConnectionError)", offline=True)
        reply = self.answer(url)
        if params.get("point") in self.alerts_at:
            reply = {**reply, "features": self.alerts_at[params["point"]]}
        if isinstance(reply, int):
            raise FetchError(f"{url} answered {reply}", reply)
        return reply
