"""Turns a ZIP code or coordinates into a place. ZIP codes are looked up offline."""
import gzip
import os
import re

from core.user_manager import UserError

ZIP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zipcodes.csv.gz")


def find_place(text):
    """{'name', 'lat', 'lon'} from '07462' or '41.19,-74.53'. Raises UserError."""
    text = text.strip()
    if re.fullmatch(r"\d{5}(-\d{4})?", text):
        return _find_zip(text[:5])
    match = re.fullmatch(r"(-?\d{1,2}(?:\.\d+)?)\s*,\s*(-?\d{1,3}(?:\.\d+)?)", text)
    if match:
        lat, lon = float(match[1]), float(match[2])
        if abs(lat) <= 90 and abs(lon) <= 180:
            return {"name": "", "lat": round(lat, 4), "lon": round(lon, 4)}
    raise UserError("Send a 5-digit ZIP code, or latitude,longitude.")


def _find_zip(code):
    with gzip.open(ZIP_FILE, "rt", encoding="utf-8") as f:
        for line in f:
            if line.startswith(code):
                _, lat, lon, city, state = line.rstrip("\n").split(",")
                return {"name": f"{city}, {state}", "lat": float(lat), "lon": float(lon)}
    raise UserError(f"I don't know ZIP code {code}. Try one nearby, or latitude,longitude.")
