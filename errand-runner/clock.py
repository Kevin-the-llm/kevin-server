"""clock -- Kevin sets a timer or an alarm in the clock app of the person's
own phone, and cancels or changes an alarm there.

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


def time_in_words(hour, minute):
    """(19, 5) -> "7:05 pm"."""
    half = "am" if hour < 12 else "pm"
    return "%d:%02d %s" % (hour % 12 or 12, minute, half)


def alarm(time, label=""):
    """The answer for an alarm, or a refusal that starts with "Not"."""
    at = parse_time(time)
    if not at:
        return "Not set. Give the time like 7:30 am or 19:30."
    label = _label(label)
    form = json.dumps({"device": "clock", "do": "alarm", "hour": at[0],
                       "minute": at[1], "label": label})
    return form + "\nThe clock app on this phone now has an alarm for %s%s." % (
        time_in_words(*at), (" (%s)" % label) if label else "")


# What the clock app is asked to cancel when no time is named. "only" cancels
# the one alarm there is; with more of them the clock app lets the person pick.
WHICH_ALARMS = {
    "only": "your alarm. If you have more than one, pick it there",
    "next": "your next alarm",
    "all": "all your alarms",
}


def cancel_alarm(which="only"):
    """The answer that cancels the alarm at a time ("7 am"), or "next", "all"
    or "only". A refusal starts with "Not".

    The clock app never tells Kevin what it did, so the words don't claim it."""
    which = str(which or "only").strip().lower()
    form = {"device": "clock", "do": "cancel_alarm", "which": which}
    if which in WHICH_ALARMS:
        said = WHICH_ALARMS[which]
    else:
        at = parse_time(which)
        if not at:
            return "Not cancelled. Give the time like 7:30 am, or say next or all."
        form.update({"which": "time", "hour": at[0], "minute": at[1]})
        said = "your %s alarm" % time_in_words(*at)
    return json.dumps(form) + "\nI opened the clock app and asked it to cancel %s." % said


def change_alarm(old_time, new_time):
    """The answer that moves an alarm to another time, or a refusal that
    starts with "Not". A phone's clock app can't move one, so the app sets the
    new alarm and cancels the old one."""
    old = parse_time(old_time)
    new = parse_time(new_time)
    if not old or not new:
        return "Not changed. Give the old and the new time like 7:30 am."
    if old == new:
        return "Not changed. The old and the new time are the same."
    form = json.dumps({"device": "clock", "do": "change_alarm",
                       "old_hour": old[0], "old_minute": old[1],
                       "hour": new[0], "minute": new[1]})
    return form + ("\nI set an alarm for %s, and asked the clock app to cancel "
                   "the one for %s." % (time_in_words(*new), time_in_words(*old)))


def cancel_timer():
    """The answer for "cancel the timer". Android lets no other app stop a
    timer that still runs, so the clock app opens for that one tap."""
    form = json.dumps({"device": "clock", "do": "cancel_timer"})
    return form + ("\nI asked the clock app to stop a timer that rings. I can't stop "
                   "one that is still running, so I opened your timers for that.")
