"""checks.py -- the looks an errand can take. Plain Python, no model.

Each check gets the errand and a `world` (the few things it may touch) and
returns (message or None, memo). A message means "tell the person"; None means
"nothing new". The memo is what the check wants to remember for next time, so
the same news is told once.

🔒 Text from a web page or an email never leaves this file. A check reduces it
to a fact -- "changed", a number, "the keyword is there" -- and the message is
built from the errand's own fields. The chat model never reads fetched text,
so a page cannot talk to it.
"""
import datetime as dt
import hashlib
import html.parser
import re

SKIP = {"script", "style", "noscript", "template", "svg", "head", "iframe"}


class _Visible(html.parser.HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        hidden = ("hidden" in a or a.get("aria-hidden") == "true"
                  or re.search(r"display\s*:\s*none|visibility\s*:\s*hidden",
                               a.get("style") or ""))
        if tag in SKIP or hidden or self.skip:
            if tag not in ("br", "img", "input", "meta", "link", "hr"):
                self.skip += 1

    def handle_endtag(self, tag):
        if self.skip and tag not in ("br", "img", "input", "meta", "link", "hr"):
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def visible(page):
    """The words a person would see, on one line."""
    p = _Visible()
    try:
        p.feed(page)
    except Exception:  # noqa: BLE001 -- broken HTML: use what was read so far
        pass
    return " ".join(" ".join(p.out).split())


def page_changed(e, world):
    text = visible(world.fetch(e["params"]["url"]))
    digest = hashlib.sha256(text.encode()).hexdigest()
    if e["memo"] is None or e["memo"] == digest:
        return None, digest                  # first look, or no change
    return "The page changed: %s" % e["params"]["url"], digest


NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


def number_after(text, label):
    """The first number within 80 characters after `label`, or None."""
    i = text.lower().find(label.lower())
    if i < 0:
        return None
    m = NUMBER.search(text[i + len(label): i + len(label) + 80])
    return float(m.group().replace(",", "")) if m else None


def number_crosses(e, world):
    p = e["params"]
    n = number_after(visible(world.fetch(p["url"])), p["label"])
    if n is None:
        return None, e["memo"]               # label gone: say nothing, keep state
    hit = n > p["threshold"] if p["direction"] == "above" else n < p["threshold"]
    if hit and e["memo"] != "hit":           # tell once, when it crosses
        return ("\"%s\" is now %g, %s %g: %s" % (
            p["label"], n, p["direction"], p["threshold"], p["url"]), "hit")
    return None, "hit" if hit else "clear"


def weather(e, world):
    p = e["params"]
    end = world.now + dt.timedelta(days=p["within_days"])
    told = set(e["memo"] or [])
    for period in world.forecast():
        start = dt.datetime.fromisoformat(period["startTime"])
        if start > end or period["startTime"] in told:
            continue
        rain = (period.get("probabilityOfPrecipitation") or {}).get("value") or 0
        temp = period.get("temperature")
        what, v = p["what"], p["value"]
        hit = ((what == "rain_chance_at_least" and rain >= v)
               or (what == "temp_below" and temp is not None and temp < v)
               or (what == "temp_above" and temp is not None and temp > v))
        if hit:
            told.add(period["startTime"])
            said = ("rain chance %d%%" % rain if what == "rain_chance_at_least"
                    else "temperature %s" % temp)
            return ("Forecast for %s: %s." % (period.get("name") or
                                              period["startTime"][:10], said),
                    sorted(told)[-30:])
    return None, sorted(told)[-30:]


def calendar_soon(e, world):
    end = world.now + dt.timedelta(hours=e["params"]["within_hours"])
    told = set(e["memo"] or [])
    for ev in world.events(world.now, end):
        key = "%s|%s" % (ev.get("uid") or ev.get("summary"), ev.get("start"))
        if key not in told:
            told.add(key)
            return ("Coming up on Kevin's calendar: %s (%s)." % (
                str(ev.get("summary", "an event"))[:80],
                str(ev.get("start", ""))[:16].replace("T", " ")),
                sorted(told)[-50:])
    return None, sorted(told)[-50:]


def remind(e, world):
    return "Reminder: %s" % e["params"]["text"], "done"


RUN = {"page_changed": page_changed, "number_crosses": number_crosses,
       "weather": weather, "calendar_soon": calendar_soon,
       "remind": remind}
