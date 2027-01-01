"""quick_clock -- "set a timer for 5 minutes" and "wake me up at 6:30",
done without the chat model (quick.py).

Only plain sentences are matched. Anything else, or any doubt, is None and
the chat model gets the ask, as before. The answer is the same one the chat's
set_timer and set_alarm tools give (clock.py), so the app runs it the same way.
"""
import re

import clock

_FILLER = re.compile(
    r"^(?:(?:hey|hi|ok|okay)\s+)?(?:kevin\s+)?(?:(?:can|could|would|will) you\s+)?"
    r"(?:please\s+)?")

NUMBER_WORDS = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
TENS_WORDS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
              "sixty": 60, "ninety": 90}
UNIT_SECONDS = {"h": 3600, "m": 60, "s": 1}    # by the unit's first letter

_NUMBER = r"(?:\d+|[a-z]+(?: [a-z]+)?)"
_UNIT = r"(?:hour|hr|minute|min|second|sec)s?"
_DURATION_PART = re.compile(r"(" + _NUMBER + r") (" + _UNIT + r")(?: and a half)?")
_LABEL = r"(?: (?:for|called|named) (?:the )?(?P<label>[a-z]+(?: [a-z]+){0,2}))?"

TIMER_PATTERNS = [
    re.compile(r"^(?:set|start|make)?(?: a| an)? ?timer (?:for )?(?P<length>.+?)" + _LABEL + "$"),
    re.compile(r"^(?:set|start|make)?(?: a| an)? ?(?P<length>.+?) timer" + _LABEL + "$"),
]

_TIME = r"(?P<hour>\d{1,2})(?:[: ](?P<minute>\d{2}))?(?: ?(?P<half>am|pm))?(?: oclock)?"
_PART_OF_DAY = r"(?: (?P<day_part>in the morning|in the afternoon|in the evening|tonight|at night))?"
ALARM_PATTERNS = [
    re.compile(r"^(?:set|make)?(?: an| the| my)? ?alarm (?:for|at) " + _TIME + _PART_OF_DAY + "$"),
    re.compile(r"^(?P<wake>wake me(?: up)?) at " + _TIME + _PART_OF_DAY + "$"),
]

WHOLE_TIME = re.compile("^" + _TIME + _PART_OF_DAY + "$")


def clean(text):
    """Lower case, "6.30 p.m." as "6:30 pm", no other signs, no "hey Kevin"."""
    t = str(text or "").lower()
    t = re.sub(r"\b([ap])\.\s?m\.?", r"\1m", t)
    t = re.sub(r"(\d)\.(\d\d)\b", r"\1:\2", t)
    t = t.replace("o'clock", "oclock").replace("'", "")
    t = re.sub(r"[^a-z0-9: ]+", " ", t)
    t = " ".join(t.split())
    t = _FILLER.sub("", t)
    return re.sub(r" (?:please|kevin|thanks|thank you)$", "", t).strip()


def number(text):
    """7, "seven" or "twenty five" as a number, or None."""
    if text.isdigit():
        return int(text)
    if text in NUMBER_WORDS:
        return NUMBER_WORDS[text]
    if text in TENS_WORDS:
        return TENS_WORDS[text]
    words = text.split()
    if len(words) == 2 and words[0] in TENS_WORDS and words[1] in NUMBER_WORDS:
        ones = NUMBER_WORDS[words[1]]
        if 1 <= ones <= 9 and words[1] not in ("a", "an"):
            return TENS_WORDS[words[0]] + ones
    return None


def duration(text):
    """Seconds in "5 minutes", "an hour and 30 minutes", "a minute and a half"
    or "half an hour", or None when any word is not part of a length."""
    if text in ("half an hour", "a half hour", "half hour"):
        return 1800
    total = 0
    position = 0
    for part in _DURATION_PART.finditer(text):
        between = text[position:part.start()].strip()
        if between not in ("", "and"):
            return None
        amount = number(part.group(1))
        if amount is None:
            return None
        unit_seconds = UNIT_SECONDS[part.group(2)[0]]
        seconds = amount * unit_seconds
        if part.group(0).endswith("and a half"):
            seconds += unit_seconds // 2
        total += seconds
        position = part.end()
    if position != len(text) or total == 0:
        return None
    return total


def alarm_hour(match):
    """The hour on a 24-hour clock, or None when am or pm is unclear."""
    hour = int(match.group("hour"))
    half = match.group("half")
    day_part = match.group("day_part")
    if day_part in ("tonight", "at night") and not half:
        # "12 tonight" is midnight, and "2 at night" could be 2 am or 2 pm.
        if hour == 12:
            return 0
        if hour < 5:
            return None
    if day_part == "in the morning":
        half = half or "am"
    elif day_part:
        half = half or "pm"
    if half:
        if not 1 <= hour <= 12:
            return None
        return hour % 12 + (12 if half == "pm" else 0)
    if hour == 0 or hour > 12 or match.group("hour").startswith("0"):
        return hour if hour <= 23 else None
    if match.groupdict().get("wake"):
        return hour % 12
    return None


def time_of_day(text):
    """"7:30 pm" or "7 in the morning" -> "19:30" or "7:00", or None when it
    is no time, or am or pm is unclear."""
    match = WHOLE_TIME.match(text)
    if not match:
        return None
    hour = alarm_hour(match)
    if hour is None:
        return None
    return "%d:%02d" % (hour, int(match.group("minute") or 0))


def done(answer):
    """clock.py's answer -> {"text", "form"}, or None for a refusal."""
    form, _, words = answer.partition("\n")
    if not words:
        return None
    return {"text": words, "form": form}


def timer(t):
    """A timer ask -> {"text", "form"}, or None."""
    for pattern in TIMER_PATTERNS:
        match = pattern.match(t)
        if not match:
            continue
        seconds = duration(match.group("length"))
        if seconds:
            return done(clock.timer(seconds=seconds, label=match.group("label") or ""))
    return None


def alarm(t):
    """An alarm ask -> {"text", "form"}, or None."""
    for pattern in ALARM_PATTERNS:
        match = pattern.match(t)
        if not match:
            continue
        hour = alarm_hour(match)
        if hour is None:
            return None
        minute = int(match.group("minute") or 0)
        return done(clock.alarm("%d:%02d" % (hour, minute)))
    return None


def answer(text):
    """-> {"text", "form", "detail"} for a timer or an alarm, or None."""
    t = clean(text)
    if not t or len(t) > 120:
        return None
    got = timer(t) or alarm(t)
    if got:
        got["detail"] = t
    return got
