"""maps -- Kevin starts navigation in Google Maps on the person's own phone.

Like music.py: the server only checks the request and writes it in a fixed
form. The first line of the answer is the form, as JSON; the Kevin app reads
only that line and opens Google Maps on the same device. The second line is
plain words for the model to pass on.
"""
import json
import re

MODES = {"driving": "driving", "walking": "walking", "bicycling": "biking",
         "two-wheeler": "on a scooter"}
SAME = {"drive": "driving", "car": "driving", "walk": "walking",
        "foot": "walking", "bike": "bicycling", "bicycle": "bicycling",
        "cycling": "bicycling", "biking": "bicycling", "motorcycle": "two-wheeler",
        "scooter": "two-wheeler"}
MAX_PLACE = 120


def navigate(destination, mode="driving"):
    """The answer for "navigate to <destination>", or a refusal that starts
    with "Not"."""
    place = re.sub(r"[\x00-\x1f\x7f]+", " ", str(destination or ""))
    place = " ".join(place.split())[:MAX_PLACE]
    if len(place) < 2:
        return "Not started. Say where to go: an address, a place or a business."
    how = re.sub(r"[^a-z-]", "", str(mode or "driving").lower())
    how = SAME.get(how, how)
    if how not in MODES:
        how = "driving"
    form = json.dumps({"device": "maps", "do": "navigate", "to": place, "mode": how})
    return form + "\nGoogle Maps on this phone now starts %s directions to: %s." % (
        MODES[how], place)
