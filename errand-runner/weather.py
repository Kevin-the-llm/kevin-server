"""weather.py -- what the sky does now, for the Kevin app.

The app draws the weather behind its home screen. It asks here, and gets one
word for the sky (Python picks it from the forecast; no model reads it), the
temperature, and the chance of rain. The place is the home that Home Assistant
knows, or the ZIP code the person chose (worker.where). It is never sent to
the app.

The forecast service is asked at most once in 30 minutes for each place. If
it does not answer, the last good answer is given for up to 3 hours.
"""
import time

SKIES = ("clear", "cloudy", "rain", "snow", "storm", "fog", "wind")
FRESH = 30 * 60
KEEP = 3 * 3600

_last = {}              # place -> [when, answer]


def sky(text, rain_chance=0):
    """One of SKIES for a short forecast like 'Chance Rain Showers'."""
    t = (text or "").lower()
    # "Chance" and "Slight Chance" with a low number: it will most likely
    # stay dry, so the app shows the clouds and not the rain.
    wet = "chance" not in t or (rain_chance or 0) >= 50
    if wet and ("thunder" in t or "t-storm" in t or "tstorm" in t):
        return "storm"
    if wet and any(w in t for w in ("snow", "flurr", "sleet", "blizzard",
                                    "wintry", "freezing", "ice")):
        return "snow"
    if wet and any(w in t for w in ("rain", "shower", "drizzle")):
        return "rain"
    if any(w in t for w in ("fog", "haze", "mist", "smoke")):
        return "fog"
    if any(w in t for w in ("wind", "breezy", "blustery")):
        return "wind"
    if "sunny" in t or "clear" in t or "fair" in t:
        return "clear"
    if "cloud" in t or "overcast" in t or not wet:
        return "cloudy"
    return "clear"


def from_periods(periods):
    """The answer for the app, from the forecast periods (the first is now)."""
    if not periods:
        return None
    p = periods[0]
    chance = (p.get("probabilityOfPrecipitation") or {}).get("value") or 0
    text = str(p.get("shortForecast") or "")[:80]
    return {"sky": sky(text, chance), "text": text,
            "temp": p.get("temperature"),
            "unit": p.get("temperatureUnit") or "F",
            "rain_chance": int(chance), "day": bool(p.get("isDaytime", True))}


def now(forecast, clock=time.time, place="house"):
    """The answer, or None if there is none. `forecast()` gives the periods;
    `place` keeps each place's answer apart (a ZIP code, or "house")."""
    t = clock()
    when, last = _last.get(place, (0.0, None))
    if last is not None and t - when < FRESH:
        return last
    try:
        got = from_periods(forecast())
    except Exception:           # the service is off, or Home Assistant is
        got = None
    if got is not None:
        _last[place] = [t, got]
        return got
    return last if t - when < KEEP else None
