"""Reads the National Weather Service API (api.weather.gov) and tidies its answers.

Documentation: https://www.weather.gov/documentation/services-web-api
Any value in its replies may be missing, so nothing here assumes one is present.
"""
from datetime import datetime

from services.http import FetchError

BASE = "https://api.weather.gov"
SPEED = {"km_h-1": 0.621371, "m_s-1": 2.236936, "kt": 1.150779, "mi_h-1": 1.0}


class NotCovered(Exception):
    """The Weather Service has no forecast for this place."""


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def when(text):
    try:
        return int(datetime.fromisoformat(text).timestamp())
    except (TypeError, ValueError):
        return None


def measure(item, kind):
    """A measurement in US units. The API says which unit it used."""
    item = item or {}
    value = number(item.get("value"))
    unit = str(item.get("unitCode") or "").rsplit(":", 1)[-1]
    if value is None:
        return None
    if kind == "temperature":
        return value if unit == "degF" else value * 9 / 5 + 32
    if kind == "speed":
        return value * SPEED.get(unit, SPEED["km_h-1"])
    if kind == "rain":
        return value / 25.4 if unit == "mm" else value * 39.3701
    return value


class WeatherService:
    """One method per question asked of the API."""

    def __init__(self, http):
        self._http = http

    def grid(self, lat, lon):
        """The forecast address, stations and time zone for a point."""
        try:
            p = self._http.get_json(f"{BASE}/points/{lat:.4f},{lon:.4f}")["properties"]
            stations = self._http.get_json(p["observationStations"])["features"]
            near = (p.get("relativeLocation") or {}).get("properties") or {}
            return {
                "forecast": p["forecast"],
                "timezone": p.get("timeZone") or "",
                "near": f"{near['city']}, {near['state']}" if near.get("city") else "",
                "stations": [s["properties"]["stationIdentifier"] for s in stations[:4]],
            }
        except FetchError as e:
            if e.status == 404:
                raise NotCovered("The National Weather Service doesn't cover that "
                                 "place.") from None
            raise
        except (KeyError, TypeError, AttributeError):
            raise FetchError("The Weather Service sent an unexpected reply") from None

    def observation(self, station):
        """The latest reading from a station, or None if it has no temperature."""
        p = self._http.get_json(f"{BASE}/stations/{station}/observations/latest"
                                ).get("properties") or {}
        observed_at, temp = when(p.get("timestamp")), measure(p.get("temperature"), "temperature")
        if observed_at is None or temp is None:
            return None
        feels = [measure(p.get(k), "temperature") for k in ("windChill", "heatIndex")]
        return {
            "station": station, "observed_at": observed_at, "temp_f": temp,
            "feels_f": next((f for f in feels if f is not None), None),
            "conditions": str(p.get("textDescription") or ""),
            "humidity": measure(p.get("relativeHumidity"), "percent"),
            "wind_mph": measure(p.get("windSpeed"), "speed"),
            "wind_from": measure(p.get("windDirection"), "degrees"),
            "gust_mph": measure(p.get("windGust"), "speed"),
            "rain_in": measure(p.get("precipitationLastHour"), "rain"),
        }

    def forecast(self, url):
        """Half-day periods for the coming week."""
        p = self._http.get_json(url, units="us").get("properties") or {}
        periods = []
        for item in p.get("periods") or []:
            starts, ends = when(item.get("startTime")), when(item.get("endTime"))
            if starts is None or ends is None:
                continue
            temp = number(item.get("temperature"))
            rain = number((item.get("probabilityOfPrecipitation") or {}).get("value"))
            wind = f"{item.get('windDirection') or ''} {item.get('windSpeed') or ''}".strip()
            periods.append({
                "starts_at": starts, "ends_at": ends, "name": str(item.get("name") or ""),
                "daytime": bool(item.get("isDaytime")),
                "temp_f": None if temp is None else round(temp),
                "rain_pct": None if rain is None else round(rain),
                "wind": wind, "summary": str(item.get("shortForecast") or ""),
            })
        if not periods:
            raise FetchError("The Weather Service sent an empty forecast")
        return periods

    def alerts(self, lat, lon):
        """Alerts in effect at a point. Tests and exercises are left out."""
        reply = self._http.get_json(f"{BASE}/alerts/active", point=f"{lat:.4f},{lon:.4f}")
        if not isinstance(reply.get("features"), list):
            raise FetchError("The Weather Service sent an unexpected alert list")
        found = []
        for feature in reply["features"]:
            p = feature.get("properties") or {}
            starts = when(p.get("onset")) or when(p.get("effective")) or when(p.get("sent"))
            ends = when(p.get("ends")) or when(p.get("expires"))
            if (p.get("status") != "Actual" or p.get("messageType") not in ("Alert", "Update")
                    or not p.get("id") or not p.get("event") or starts is None or ends is None):
                continue
            found.append({
                "id": p["id"], "event": p["event"], "severity": p.get("severity") or "Unknown",
                "area": p.get("areaDesc") or "", "description": p.get("description") or "",
                "instruction": p.get("instruction") or "", "starts_at": starts, "ends_at": ends,
                "replaces": [r.get("identifier") for r in p.get("references") or []],
            })
        return found
