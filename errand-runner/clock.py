"""clock -- Kevin sets a timer or an alarm in the clock app of the person's
own phone.

Like music.py and maps.py: the server only checks the request and writes it
in a fixed form on the first line of its answer, as JSON. The Kevin app reads
only that line and tells the phone's clock app. The second line is plain
words for the model to pass on.
"""
import json
import re

MAX_TIMER = 24 * 60 * 60        # Android's own limit for a timer
MAX_LABEL = 40


def _label(text):
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or ""))
    return " ".join(text.split())[:MAX_LABEL]


def _number(x):
    try:
        return float(x or 0)
    except (TypeError, ValueError):
        return 0.0


def _long(seconds):
    h, rest = divmod(seconds, 3600)
    m, s = divmod(rest, 60)
    parts = [("%d hour%s" % (h, "" if h == 1 else "s")) if h else "",
             ("%d minute%s" % (m, "" if m == 1 else "s")) if m else "",
             ("%d second%s" % (s, "" if s == 1 else "s")) if s else ""]
    return " ".join(p for p in parts if p)


def timer(hours=0, minutes=0, seconds=0, label=""):
    """The answer for a timer, or a refusal that starts with "Not"."""
    total = int(round(_number(hours) * 3600 + _number(minutes) * 60 + _number(seconds)))
    if total < 1:
        return "Not set. Say how long the timer is."
    if total > MAX_TIMER:
        return "Not set. A timer is at most 24 hours. Use an alarm for a later time."
    label = _label(label)
    form = json.dumps({"device": "clock", "do": "timer", "seconds": total, "label": label})
    return form + "\nThe clock app on this phone now has a timer of %s%s." % (
        _long(total), (" (%s)" % label) if label else "")


def parse_time(text):
    """(hour, minute) of "7:30", "07:30", "7:30 pm", "7 am", "19.30", or None."""
    t = str(text or "").strip().lower().replace(".", ":")
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(a|p)?:?m?:?", t)
    if not m:
        return None
    hour, minute, half = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if half:
        if not 1 <= hour <= 12:
            return None
        hour = hour % 12 + (12 if half == "p" else 0)
    if hour > 23 or minute > 59:
        return None
    return hour, minute


def alarm(time, label=""):
    """The answer for an alarm, or a refusal that starts with "Not"."""
    at = parse_time(time)
    if not at:
        return "Not set. Give the time like 7:30 am or 19:30."
    label = _label(label)
    form = json.dumps({"device": "clock", "do": "alarm", "hour": at[0],
                       "minute": at[1], "label": label})
    said = "%d:%02d %s" % (at[0] % 12 or 12, at[1], "am" if at[0] < 12 else "pm")
    return form + "\nThe clock app on this phone now has an alarm for %s%s." % (
        said, (" (%s)" % label) if label else "")
