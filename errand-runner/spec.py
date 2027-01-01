"""spec.py -- what an errand is, checked in plain Python.

The chat model fills in a form (the arguments of create_errand). This file
decides whether the form is a real errand. A form that does not pass is
REFUSED with a reason the model can say to the person -- it is never
"repaired" into a guess.

An errand:

    kind      what to watch, or "remind"
    params    the details, different for every kind (see KINDS)
    every     how often to look, in minutes
    until     when it stops, ISO date-time; at most MAX_DAYS from now
    note      one short line the person will see when it fires
"""
import datetime as dt
import re

import schedule

MAX_LIVE = 20            # live errands per person
MAX_DAYS = 90            # no errand lives longer
DEFAULT_DAYS = 30
MIN_WEB_EVERY = 60       # minutes: a web page is looked at once an hour at most
MIN_EVERY = 15           # minutes: everything else
MAX_NOTE = 200
MAX_REQUEST = 300
MAX_LOOK_DAYS = 14
# "Remind me to take my pills", "tell me to drink water". Not "remind me what to
# pack" or "remind me of anything to bring": there Kevin has something to look up.
REMINDS = re.compile(
    r"(?i)(please\s+)?"
    r"(remind(er)?(\s+(?!(what|which|how|where|when|of|about)\b)\S+){0,3}|tell\s+\S+)"
    r"\s+(to|that)\b")
# "Remind me to take an umbrella if it rains": a reminder can't look at the weather.
HAS_CONDITION = re.compile(r"(?i)\b(if|unless|whether|depending)\b")


class Invalid(ValueError):
    """The form is not an errand. The message is safe to show."""


def _text(v, name, limit=200):
    if not isinstance(v, str) or not v.strip():
        raise Invalid("'%s' is missing." % name)
    v = " ".join(v.split())
    if len(v) > limit:
        raise Invalid("'%s' is too long (limit %d)." % (name, limit))
    return v


def _number(v, name, lo, hi):
    if isinstance(v, bool) or not isinstance(v, (int, float, str)):
        raise Invalid("'%s' must be a number." % name)
    try:
        n = float(v)
    except ValueError:
        raise Invalid("'%s' must be a number." % name) from None
    if not lo <= n <= hi:
        raise Invalid("'%s' must be between %s and %s." % (name, lo, hi))
    return n


def _choice(v, name, options):
    if v not in options:
        raise Invalid("'%s' must be one of: %s." % (name, ", ".join(options)))
    return v


def _url(v):
    v = _text(v, "url", 500)
    if not re.match(r"https?://[^\s/]+", v):
        raise Invalid("'url' must start with http:// or https://.")
    return v


def read_when(v, name):
    """A local datetime from an ISO string. A time with no zone is local to the
    server, which is the house, with the offset of that day: a clock change can
    come before it."""
    if not isinstance(v, str):
        raise Invalid("'%s' must be a date and time, like 2026-12-01T17:00." % name)
    try:
        t = dt.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
        return t.astimezone()
    except (ValueError, OverflowError):
        raise Invalid("'%s' must be a date and time, like 2026-12-01T17:00."
                      % name) from None


def _page_changed(p, now):
    return {"url": _url(p.get("url"))}


def _number_crosses(p, now):
    return {"url": _url(p.get("url")),
            # Words on the page that come right before the number, e.g. "Price".
            "label": _text(p.get("label"), "label", 60),
            "direction": _choice(p.get("direction"), "direction",
                                 ("above", "below")),
            "threshold": _number(p.get("threshold"), "threshold", -1e12, 1e12)}


def _weather(p, now):
    what = _choice(p.get("what"), "what",
                   ("rain_chance_at_least", "temp_below", "temp_above"))
    limits = (0, 100) if what == "rain_chance_at_least" else (-80, 140)
    return {"what": what,
            "value": _number(p.get("value"), "value", *limits),
            "within_days": int(_number(p.get("within_days", 2), "within_days",
                                       1, 7))}


def _calendar_soon(p, now):
    return {"within_hours": int(_number(p.get("within_hours", 24),
                                        "within_hours", 1, 168))}


def _remind(p, now):
    at = read_when(p.get("at"), "at")
    if at <= now:
        raise Invalid("'at' is in the past.")
    return {"at": at.isoformat(timespec="minutes"),
            "text": _text(p.get("text"), "text", MAX_NOTE)}


# kind -> (check its params, does it read a web page the person named?)
KINDS = {
    "page_changed": (_page_changed, True),
    "number_crosses": (_number_crosses, True),
    "weather": (_weather, False),
    "calendar_soon": (_calendar_soon, False),
    "remind": (_remind, False),
}


def validate(form, now=None, max_days=MAX_DAYS):
    """A clean errand dict from the model's form, or Invalid."""
    now = now or dt.datetime.now().astimezone()
    if not isinstance(form, dict):
        raise Invalid("The errand is not a form.")
    kind = form.get("kind")
    if kind not in KINDS:
        raise Invalid("I do not know that kind of errand. I can do: %s."
                      % ", ".join(sorted(KINDS)))
    check, web = KINDS[kind]
    params = form.get("params")
    if not isinstance(params, dict):
        raise Invalid("'params' is missing.")
    params = check(params, now)

    if kind == "remind":
        every = 0
        until = read_when(params["at"], "at")
    else:
        floor = MIN_WEB_EVERY if web else MIN_EVERY
        every = int(_number(form.get("every", floor), "every", 1, 7 * 24 * 60))
        every = max(every, floor)           # asking for faster is not an error
        if form.get("until"):
            until = read_when(form["until"], "until")
        else:
            until = now + dt.timedelta(days=DEFAULT_DAYS)
        if until <= now:
            raise Invalid("'until' is in the past.")
    if until > now + dt.timedelta(days=max_days):
        raise Invalid("An errand can run for %d days at most." % max_days)

    note = form.get("note") or ""
    if not isinstance(note, str):
        raise Invalid("'note' must be text.")
    note = " ".join(note.split())[:MAX_NOTE]
    return {"kind": kind, "params": params, "every": every,
            "until": until.isoformat(timespec="minutes"), "note": note}


def _only_reminds(request):
    """True for a fixed sentence at a set time, with nothing to look up."""
    return bool(REMINDS.match(request)) and not HAS_CONDITION.search(request)


def routine(request, time, weekdays, look_days):
    """A clean routine from the model's form, or Invalid. It has no end: it runs
    until the person stops it."""
    checked_request = _text(request, "request", MAX_REQUEST)
    if _only_reminds(checked_request):
        raise Invalid("This is a reminder, not a routine. Call create_errand with kind "
                      "remind, and say in 'repeats' when it comes back.")
    checked_time = schedule.read_time(time)
    if checked_time is None:
        raise Invalid("'time' must look like 17:00.")
    checked_weekdays = schedule.read_weekdays(weekdays)
    if checked_weekdays is None:
        raise Invalid("'weekdays' must be a list of names like Sunday.")
    params = {"request": checked_request,
              "time": checked_time, "weekdays": checked_weekdays,
              "look_days": int(_number(look_days, "look_days", 1, MAX_LOOK_DAYS))}
    return {"kind": "routine", "params": params, "every": 0, "until": "", "note": ""}


def describe(e):
    """One plain sentence a person can check: what the errand will do."""
    p, k = e["params"], e["kind"]
    if k == "routine":
        return "%s: %s" % (schedule.describe(p["weekdays"], p["time"]), p["request"])
    if k == "remind":
        return "Remind you at %s: %s" % (p["at"].replace("T", " ")[:16], p["text"])
    what = {
        "page_changed": lambda: "tell you when this page changes: %s" % p["url"],
        "number_crosses": lambda: "tell you when \"%s\" on %s goes %s %g" % (
            p["label"], p["url"], p["direction"], p["threshold"]),
        "weather": lambda: "tell you when the forecast for the next %d day(s) "
                           "shows %s" % (p["within_days"], {
                               "rain_chance_at_least": "a rain chance of %g%% or more",
                               "temp_below": "a temperature below %g",
                               "temp_above": "a temperature above %g",
                           }[p["what"]] % p["value"]),
        "calendar_soon": lambda: "tell you about events on Kevin's "
                                 "calendar %d hour(s) before they start"
                                 % p["within_hours"],
    }[k]()
    hours = e["every"] / 60
    how = ("every %d minutes" % e["every"] if e["every"] < 60 else
           "every hour" if hours == 1 else "every %g hours" % hours)
    return "Look %s and %s. It stops on %s." % (how, what, e["until"][:10])
