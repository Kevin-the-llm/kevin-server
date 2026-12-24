"""forecast.py -- the weather card the Kevin app draws, for any place and day.

Like apps.py: the server finds the facts and writes them in a fixed form. The
first line of the answer is the form, as JSON. The app reads only that line
(from the tool's own output, never from the model's words) and draws the card.

The time that was asked about picks the card, never the wording:
  hours  one day: hour by hour
  days   two or more days: day by day, up to 16 days ahead

The numbers come from Open-Meteo (no key), which has hours, days and "now" for
the whole world in one answer. It gets the place rounded to about a kilometer.
The name of the town at home comes from the National Weather Service.

The fetcher is passed in, so the tests need no network.
"""
import datetime as dt
import json
import time
import urllib.parse

import apps

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
NWS_POINT_URL = "https://api.weather.gov/points/%.4f,%.4f"
# Approved for these calls only, never for other errands (as apps.PLAY_HOSTS).
HOSTS = frozenset({"api.open-meteo.com", "geocoding-api.open-meteo.com"})

MAX_DAYS = 16
HOURS_SHOWN = 24
FRESH = 15 * 60
MAX_CACHED_PLACES = 50
HOME = "Home"

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday",
            "saturday", "sunday")
WIND_FROM = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")

# Open-Meteo's weather code -> (the app's icon, words).
CONDITIONS = {
    0: ("clear", "Sunny"), 1: ("clear", "Mostly sunny"),
    2: ("partly", "Partly cloudy"), 3: ("cloudy", "Cloudy"),
    45: ("fog", "Foggy"), 48: ("fog", "Freezing fog"),
    51: ("rain", "Light drizzle"), 53: ("rain", "Drizzle"),
    55: ("rain", "Heavy drizzle"), 56: ("snow", "Freezing drizzle"),
    57: ("snow", "Freezing drizzle"), 61: ("rain", "Light rain"),
    63: ("rain", "Rain"), 65: ("rain", "Heavy rain"),
    66: ("snow", "Freezing rain"), 67: ("snow", "Freezing rain"),
    71: ("snow", "Light snow"), 73: ("snow", "Snow"),
    75: ("snow", "Heavy snow"), 77: ("snow", "Snow grains"),
    80: ("rain", "Rain showers"), 81: ("rain", "Rain showers"),
    82: ("rain", "Heavy showers"), 85: ("snow", "Snow showers"),
    86: ("snow", "Heavy snow showers"), 95: ("storm", "Thunderstorms"),
    96: ("storm", "Thunderstorms with hail"),
    99: ("storm", "Thunderstorms with hail"),
}
NIGHT_WORDS = {"Sunny": "Clear", "Mostly sunny": "Mostly clear"}

US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut",
    "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida",
    "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois",
    "IN": "Indiana", "IA": "Iowa", "KS": "Kansas", "KY": "Kentucky",
    "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota",
    "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire",
    "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio",
    "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont",
    "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}

_cache = {}              # (lat, lon) -> (when, Open-Meteo's answer)
_town_names = {}         # (lat, lon) -> (when, "Ankeny, IA")


class NoForecast(RuntimeError):
    """Why there is no card, in words for the person."""


def state_code(state_name):
    """'Iowa' -> 'IA', or None when it is not a US state."""
    for code, name in US_STATES.items():
        if name.lower() == state_name.lower():
            return code
    return None


def matches_region(result, region):
    """True when a geocoder result lies in `region`: a state, its two-letter
    code, or a country."""
    wanted = US_STATES.get(region.upper(), region).lower()
    state = str(result.get("admin1") or "").lower()
    country = str(result.get("country") or "").lower()
    country_code = str(result.get("country_code") or "").lower()
    return wanted in state or wanted in country or wanted == country_code


def city_label(result):
    """'Ankeny, IA' for a US town, 'Paris, France' for any other."""
    name = apps.clean(result.get("name"), 40)
    region = apps.clean(result.get("country"), 40)
    if result.get("country_code") == "US":
        state = apps.clean(result.get("admin1"), 40)
        region = state_code(state) or state
    return "%s, %s" % (name, region) if region else name


def find_city(city, region, fetch):
    """(latitude, longitude, label) of a named city."""
    # "Chicago, IL": the geocoder knows the name alone.
    name, _, after_comma = apps.clean(city, 80).partition(",")
    region = apps.clean(region or after_comma, 40)
    query = urllib.parse.urlencode({"name": name.strip(), "count": 10,
                                    "language": "en", "format": "json"})
    results = json.loads(fetch(GEOCODE_URL + "?" + query)).get("results") or []
    if not results:
        raise NoForecast("No place found named %s." % name)
    chosen = results[0]
    if region:
        for result in results:
            if matches_region(result, region):
                chosen = result
                break
    return chosen["latitude"], chosen["longitude"], city_label(chosen)


def town_name(lat, lon, fetch):
    """'Ankeny, IA' for a point in the US, else "Home"."""
    when, known = _town_names.get((lat, lon), (0.0, None))
    # "Home" can mean that the service was down, so it is asked again soon.
    keep = FRESH if known == HOME else 24 * 3600
    if known and time.time() - when < keep:
        return known
    try:
        point = json.loads(fetch(NWS_POINT_URL % (lat, lon)))
        town = point["properties"]["relativeLocation"]["properties"]
        name = apps.clean("%s, %s" % (town["city"], town["state"]), 60)
    except Exception:  # noqa: BLE001 -- the card works without the town's name
        name = HOME
    if len(_town_names) >= MAX_CACHED_PLACES:
        _town_names.clear()
    _town_names[(lat, lon)] = (time.time(), name)
    return name


def read_forecast(lat, lon, fetch):
    """Open-Meteo's answer for a point, asked at most once in 15 minutes."""
    point = (round(lat, 2), round(lon, 2))
    when, known = _cache.get(point, (0.0, None))
    if known and time.time() - when < FRESH:
        return known
    query = urllib.parse.urlencode({
        "latitude": point[0], "longitude": point[1],
        "current": "temperature_2m,weather_code,is_day",
        "hourly": "temperature_2m,precipitation_probability,weather_code,"
                  "is_day,wind_speed_10m,wind_direction_10m",
        "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                 "precipitation_probability_max,wind_speed_10m_max,"
                 "wind_direction_10m_dominant",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph",
        "timezone": "auto", "forecast_days": MAX_DAYS,
    }, safe=",")
    answer = json.loads(fetch(FORECAST_URL + "?" + query))
    if len(_cache) >= MAX_CACHED_PLACES:
        _cache.clear()
    _cache[point] = (time.time(), answer)
    return answer


def conditions(code, is_day=True):
    """(icon, words) for a weather code."""
    sky, text = CONDITIONS.get(int(code), ("cloudy", "Unclear"))
    if not is_day:
        text = NIGHT_WORDS.get(text, text)
    return sky, text


def wind_from(degrees):
    """The side the wind comes from: 270 -> 'W'."""
    if degrees is None:
        return ""
    return WIND_FROM[round(degrees / 45) % 8]


def hour_items(answer):
    """Every hour that has numbers, as the card's items."""
    hourly = answer.get("hourly") or {}
    items = []
    for index, at in enumerate(hourly.get("time") or []):
        temperature = hourly["temperature_2m"][index]
        code = hourly["weather_code"][index]
        if temperature is None or code is None:
            continue
        is_day = bool(hourly["is_day"][index])
        items.append({
            "at": at, "sky": conditions(code, is_day)[0], "day": is_day,
            "temp": round(temperature),
            "chance": round(hourly["precipitation_probability"][index] or 0),
            "wind": round(hourly["wind_speed_10m"][index] or 0),
            "from": wind_from(hourly["wind_direction_10m"][index]),
        })
    return items


def day_items(answer):
    """Every day that has numbers. The last ones can be empty when the
    longest model run is late."""
    daily = answer.get("daily") or {}
    items = []
    for index, at in enumerate(daily.get("time") or []):
        high = daily["temperature_2m_max"][index]
        low = daily["temperature_2m_min"][index]
        code = daily["weather_code"][index]
        if high is None or low is None or code is None:
            continue
        sky, text = conditions(code)
        items.append({
            "at": at, "sky": sky, "text": text,
            "high": round(high), "low": round(low),
            "chance": round(daily["precipitation_probability_max"][index] or 0),
            "wind": round(daily["wind_speed_10m_max"][index] or 0),
            "from": wind_from(daily["wind_direction_10m_dominant"][index]),
        })
    return items


def first_date(day, today):
    """The date that `day` means: "today", "tomorrow", a weekday, "weekend",
    or a date like 2026-12-30."""
    word = " ".join(str(day or "").lower().split())
    if word in ("", "now", "today", "tonight"):
        return today
    if word == "tomorrow":
        return today + dt.timedelta(days=1)
    if word == "weekend":
        # On a Sunday, the weekend that is meant is the one going on.
        if today.weekday() == 6:
            return today
        word = "saturday"
    if word in WEEKDAYS:
        days_ahead = (WEEKDAYS.index(word) - today.weekday()) % 7
        return today + dt.timedelta(days=days_ahead)
    try:
        return dt.date.fromisoformat(word)
    except ValueError:
        raise NoForecast("The day must be today, tomorrow, a weekday, "
                         "weekend, or a date like 2026-12-30.") from None


def local_now(answer, now):
    """The clock at the place itself: Paris has its own "today"."""
    offset = dt.timedelta(seconds=answer.get("utc_offset_seconds") or 0)
    moment = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    return (moment + offset).replace(tzinfo=None)


def hours_to_show(answer, date, here):
    """24 hours: from now on for today, else the whole of that day."""
    start = dt.datetime.combine(date, dt.time())
    if date == here.date():
        start = here.replace(minute=0, second=0, microsecond=0)
    first = start.isoformat(timespec="minutes")
    later = [hour for hour in hour_items(answer) if hour["at"] >= first]
    end = (start + dt.timedelta(hours=HOURS_SHOWN)).isoformat(timespec="minutes")
    return [hour for hour in later if hour["at"] < end]


def build_card(answer, place, day, days, now):
    """The form for the app. Raises NoForecast when the day is out of reach."""
    here = local_now(answer, now)
    date = first_date(day, here.date())
    if str(day).strip().lower() == "weekend":
        # On a Sunday, one day of it is left.
        days = 1 if date.weekday() == 6 else 2
    known_days = [item for item in day_items(answer)
                  if item["at"] >= here.date().isoformat()]
    wanted = [item for item in known_days if item["at"] >= date.isoformat()]
    if date < here.date():
        raise NoForecast("That day is over. The forecast starts today.")
    if not wanted or wanted[0]["at"] != date.isoformat():
        last = known_days[-1]["at"] if known_days else "no day now"
        raise NoForecast("The forecast does not reach that day. "
                         "It ends on %s." % last)

    card = {"device": "weather", "place": place, "unit": "F",
            "span": "days", "days": wanted[:days]}
    if days == 1:
        hours = hours_to_show(answer, date, here)
        if hours:
            card["span"] = "hours"
            card["hours"] = hours
    current = answer.get("current") or {}
    if date == here.date() and current.get("temperature_2m") is not None:
        is_day = bool(current.get("is_day", 1))
        sky, text = conditions(current.get("weather_code", -1), is_day)
        card["now"] = {"temp": round(current["temperature_2m"]), "sky": sky,
                       "text": text, "day": is_day}
    return card


def rain_or_snow(day):
    """What would come down on this day."""
    if day["sky"] == "snow" or day["high"] <= 32:
        return "snow"
    return "rain"


def weekday_name(day):
    return dt.date.fromisoformat(day["at"]).strftime("%A")


def say_one_day(card):
    """One day in two or three short sentences."""
    day = card["days"][0]
    where = " in " + card["place"] if card["place"] not in ("", HOME) else ""
    if "now" in card:
        now = card["now"]
        said = "It is %d°F and %s%s. Today's high is %d° and the low is %d°." % (
            now["temp"], now["text"].lower(), where, day["high"], day["low"])
    else:
        said = "%s%s: %s, with a high of %d°F and a low of %d°." % (
            weekday_name(day), where, day["text"].lower(), day["high"], day["low"])
    if day["chance"]:
        said += " The chance of %s is %d%%." % (rain_or_snow(day), day["chance"])
    return said


def say_many_days(card):
    """Several days in two or three short sentences."""
    days = card["days"]
    highs = [day["high"] for day in days]
    lows = [day["low"] for day in days]
    where = " in " + card["place"] if card["place"] not in ("", HOME) else ""
    said = "From %s to %s%s, highs go from %d° to %d°F and lows from %d° to %d°." % (
        weekday_name(days[0]), spoken_last_day(days), where,
        min(highs), max(highs), min(lows), max(lows))
    wettest = max(days, key=lambda day: day["chance"])
    if not wettest["chance"]:
        return said + " No rain or snow is expected."
    return said + " The best chance of %s is %s, at %d%%." % (
        rain_or_snow(wettest), weekday_name(wettest), wettest["chance"])


def spoken_last_day(days):
    """The last day's name, with its date once a weekday comes up twice."""
    last = dt.date.fromisoformat(days[-1]["at"])
    if len(days) < 7:
        return last.strftime("%A")
    return "%s, %s %d" % (last.strftime("%A"), last.strftime("%B"), last.day)


def say(card):
    if len(card["days"]) == 1:
        return say_one_day(card)
    return say_many_days(card)


def look(fetch, home, city="", region="", day="today", days=1, now=None,
         show_town=True):
    """The card for a place and a time, as {"form": JSON line, "text": words}.

    `home()` gives (latitude, longitude) when no city is named. `show_town`
    False keeps the town's name out, for a locked phone anyone may hold.
    """
    days = max(1, min(int(days), MAX_DAYS))
    city = str(city or "").strip()
    if city and city.lower() != "home":
        lat, lon, place = find_city(city, region, fetch)
    else:
        lat, lon = home()
        place = town_name(lat, lon, fetch) if show_town else ""
    answer = read_forecast(lat, lon, fetch)
    card = build_card(answer, place, day, days, time.time() if now is None else now)
    return {"form": json.dumps(card, separators=(",", ":")), "text": say(card)}


def tool_answer(found):
    """The chat tool's answer: the form, then words for the model."""
    return "%s\n%s The chat shows a card with all these numbers. Answer the " \
           "question in one to three short sentences, and do not list every " \
           "hour or day." % (found["form"], found["text"])
