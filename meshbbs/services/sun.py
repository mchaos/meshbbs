"""Sunrise and sunset, worked out locally so they need no internet. Accurate to ~2 minutes.

Method: the NOAA solar calculator equations (gml.noaa.gov/grad/solcalc).
"""
from datetime import datetime, timezone
from math import acos, asin, cos, degrees, radians, sin, tan


def sun_times(lat, lon, day):
    """(sunrise, sunset) as Unix times for a local calendar date, or None near the poles."""
    noon = datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp()
    noon -= lon * 240                                   # roughly local noon
    century = (noon / 86400 + 2440587.5 - 2451545) / 36525
    mean_long = radians((280.46646 + century * 36000.76983) % 360)
    anomaly = radians(357.52911 + century * 35999.05029)
    orbit = 0.016708634 - century * 0.000042037
    center = (sin(anomaly) * (1.914602 - century * 0.004817)
              + sin(2 * anomaly) * 0.019993 + sin(3 * anomaly) * 0.000289)
    true_long = radians(degrees(mean_long) + center - 0.00569)
    tilt = radians(23.439291 - century * 0.0130042)
    declination = asin(sin(tilt) * sin(true_long))
    y = tan(tilt / 2) ** 2
    equation = 4 * degrees(
        y * sin(2 * mean_long) - 2 * orbit * sin(anomaly)
        + 4 * orbit * y * sin(anomaly) * cos(2 * mean_long)
        - y * y * sin(4 * mean_long) / 2 - 1.25 * orbit * orbit * sin(2 * anomaly))
    cosine = (cos(radians(90.833)) / (cos(radians(lat)) * cos(declination))
              - tan(radians(lat)) * tan(declination))
    if abs(cosine) > 1:
        return None
    half_day = degrees(acos(cosine)) * 240
    solar_noon = noon - equation * 60
    return solar_noon - half_day, solar_noon + half_day
