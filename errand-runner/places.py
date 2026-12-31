"""places -- what Kevin Maps knows about an address or a business.

Like forecast.py: the first line of the answer is a fixed form, as JSON, and
the Kevin app draws a card from it. After it come plain words for the model.

The way there is not in it. Only the phone knows where the person is, so the
app asks Kevin Maps for the route itself.
"""
import json
import os
import re
import urllib.error
import urllib.request

# Kevin Maps' own service in the cluster. Unset: Kevin has no such tool.
MAPS_URL = os.environ.get("MAPS_URL", "").rstrip("/")
MAX_ANSWER_BYTES = 256 * 1024
MAX_QUESTION = 200
MAX_LETTERS = 120
MINUTES_A_DAY = 24 * 60

NOT_FOUND = ("Not found on the map, which has only the states around home. Say so, or "
             "search the web when that can answer the question. Never guess an address.")
NO_HOURS = "The map does not know the opening hours. If they ask for them, search the web."
CARD_WORDS = (
    "The chat shows a card with the map, these facts, and the route and travel time from "
    "where the phone is. You do not know that time: point to the card for it. Give a short "
    "summary in one to three sentences.")


class Unavailable(Exception):
    """Why there is no answer, in words for the model."""


def is_on():
    """True when Kevin Maps is set up."""
    return bool(MAPS_URL and os.environ.get("MCP_TRUSTED_SECRET", ""))


def ask_maps(person, text):
    """What Kevin Maps knows about the place in the text, for one person."""
    request = urllib.request.Request(
        MAPS_URL + "/v1/service/place", method="POST",
        data=json.dumps({"text": text}).encode(),
        headers={"X-MCP-Secret": os.environ.get("MCP_TRUSTED_SECRET", ""),
                 "X-User-Email": person, "Content-Type": "application/json"})
    try:
        # The address is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=20) as response:
            answer = json.loads(response.read(MAX_ANSWER_BYTES))
    except urllib.error.HTTPError as error:
        error.close()
        if error.code == 403:
            raise Unavailable("Kevin Maps is not turned on for this account.") from None
        raise Unavailable("The map did not answer. Say so.") from None
    except (OSError, ValueError):
        raise Unavailable("The map did not answer. Say so.") from None
    if not isinstance(answer, dict):
        raise Unavailable("The map did not answer. Say so.")
    return answer


def look_up(person, text, now):
    """The tool's answer for a place: the form for the card, then the words."""
    question = " ".join(str(text or "").split())[:MAX_QUESTION]
    if len(question) < 2:
        raise Unavailable("Say which address or place.")
    answer = ask_maps(person, question)
    if not answer.get("place"):
        return NOT_FOUND
    try:
        form = make_form(answer)
        words = describe(form, answer, now)
    # Kevin Maps is updated on its own, so its answer can have another shape.
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        raise Unavailable("The map did not answer. Say so.") from None
    return "%s\n%s" % (json.dumps(form, separators=(",", ":")), words)


def make_form(answer):
    """What the card shows."""
    place = answer["place"]
    return {
        "device": "place",
        "name": one_line(place["name"]),
        "category": one_line(place["category_name"]),
        "address": write_address(place),
        "phone": one_line(place["phone"]),
        "website": one_line(place["website"]),
        "latitude": place["latitude"],
        "longitude": place["longitude"],
        "hours": place.get("hours"),
        "at_address": [short_form(other) for other in answer.get("at_address") or []],
        "nearby": [short_form(other) for other in answer.get("nearby") or []],
    }


def short_form(place):
    """Another place on the card: only its name and what it is."""
    return {"name": one_line(place["name"]), "category": one_line(place["category_name"])}


def write_address(place):
    """The whole address on one line. A town is only its name and state."""
    state = ("%s %s" % (place["state"], place["postcode"])).strip()
    parts = []
    for part in (place["address"], place["city"], state):
        if part:
            parts.append(one_line(part))
    return ", ".join(parts)


def describe(form, answer, now):
    """The facts in plain words, for the model."""
    lines = ["Found: %s." % say_place(form["name"], form["category"], form["address"])]
    if form["at_address"]:
        lines.append("At this address: %s." % say_names(form["at_address"]))
    if form["nearby"]:
        lines.append("Near it: %s." % say_names(form["nearby"]))
    if form["phone"]:
        lines.append("Phone: %s." % form["phone"])
    is_business = answer["place"]["kind"] == "place"
    if form["hours"]:
        lines.append(say_hours(form["hours"][now.weekday()]))
    elif is_business:
        lines.append(NO_HOURS)
    others = []
    for other in answer.get("others") or []:
        others.append(say_place(one_line(other["name"]), "", write_address(other)))
    if others:
        lines.append("If they meant another one: %s." % "; ".join(others))
    lines.append(CARD_WORDS)
    return "\n".join(lines)


def say_place(name, category, address):
    """A place in a few words, like "Oak Dental (Dentist), 12 Main St, Ames"."""
    # The name of a house or a town is its address already.
    if address.startswith(name):
        return address
    words = "%s (%s)" % (name, category) if category else name
    return "%s, %s" % (words, address)


def say_names(places):
    """The names of some places, each with what it is."""
    names = []
    for place in places:
        if place["category"]:
            names.append("%s (%s)" % (place["name"], place["category"]))
        else:
            names.append(place["name"])
    return ", ".join(names)


def say_hours(spans):
    """The usual hours of today."""
    if not spans:
        return "Usually closed today."
    if spans == [[0, MINUTES_A_DAY]]:
        return "Usually open all day today."
    times = ["%s to %s" % (clock_time(opens), clock_time(closes)) for opens, closes in spans]
    return "Usual hours today: %s." % ", ".join(times)


def clock_time(minutes):
    """A time like "9 AM" or "5:30 PM". After midnight the minutes go on."""
    hours, minute = divmod(minutes % MINUTES_A_DAY, 60)
    half = "AM" if hours < 12 else "PM"
    hour = hours % 12 or 12
    if minute:
        return "%d:%02d %s" % (hour, minute, half)
    return "%d %s" % (hour, half)


def one_line(text):
    """The words on one line, without control characters."""
    words = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or "")).split()
    return " ".join(words)[:MAX_LETTERS]
