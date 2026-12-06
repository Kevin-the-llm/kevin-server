"""zips.py -- where a US ZIP code is, for a person's own weather place.

A person can type a ZIP code in the Kevin app. The weather service needs a
point on the map, so this file turns the ZIP code into the center of its
area. The list (zips.txt) is the US Census Bureau's, inside this image: a
lookup never leaves the house.
"""
import os

LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "zips.txt")

_points = {}


def clean(text):
    """The 5-digit ZIP code in `text` ("62701", " 62701-1234 "), or None."""
    z = str(text or "").strip()
    if len(z) == 10 and z[5] == "-" and z[6:].isdigit():
        z = z[:5]
    return z if len(z) == 5 and z.isdigit() else None


def _load():
    """Read zips.txt once: one "ZIP LAT LON" line each, # lines skipped."""
    with open(LIST, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if len(parts) == 3 and not parts[0].startswith("#"):
                _points[parts[0]] = (float(parts[1]), float(parts[2]))


def point(zip_code):
    """(latitude, longitude) of the ZIP code's area, or None if not known."""
    if not _points:
        _load()
    return _points.get(zip_code)
