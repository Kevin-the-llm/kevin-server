"""repeat_rules.py -- reminders and to-dos that come back, like "every Friday".

The model writes the rule as an RRULE of RFC 5545. This file checks it, finds the
first day, and says the rule in words, so the person hears what was really set.
Kevin Tasks keeps the rule and works out every later day.
"""
import datetime as dt
import re

import spec

WEEKDAYS = {"MO": "Monday", "TU": "Tuesday", "WE": "Wednesday", "TH": "Thursday",
            "FR": "Friday", "SA": "Saturday", "SU": "Sunday"}
CODES = list(WEEKDAYS)
UNITS = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}
WHICH = {"1": "first", "2": "second", "3": "third", "4": "fourth", "5": "fifth",
         "-1": "last"}
# What Kevin Tasks takes. The order is the order in the rule it gets.
PARTS = {
    "FREQ": re.compile("|".join(UNITS)),
    "INTERVAL": re.compile(r"[1-9]\d{0,2}"),
    "BYDAY": re.compile(r"(-1|[1-5])?(MO|TU|WE|TH|FR|SA|SU)(,(MO|TU|WE|TH|FR|SA|SU))*"),
    "BYMONTHDAY": re.compile(r"-1|[1-9]|[12]\d|3[01]"),
    "UNTIL": re.compile(r"\d{8}"),
    "COUNT": re.compile(r"[1-9]\d{0,3}"),
}
WORKDAYS = "MO,TU,WE,TH,FR"
# The time of day is in the reminder itself.
TIME_PARTS = ("BYHOUR", "BYMINUTE", "BYSECOND", "WKST")
# A first day can be far away: February 29 comes back after 8 years at most.
MOST_DAYS_TO_FIRST = 8 * 366


def read(text, until=""):
    """The parts of a rule by name, or None without a rule. `until` is the end that
    the model gave beside it."""
    text = str(text or "").strip().upper().removeprefix("RRULE:").strip(";")
    if not text:
        return None
    parts = {}
    for piece in text.split(";"):
        name, _, value = piece.partition("=")
        if name not in TIME_PARTS:
            parts[name] = value
    if until and "UNTIL" not in parts and "COUNT" not in parts:
        parts["UNTIL"] = spec.read_when(until, "until").strftime("%Y%m%d")
    if "UNTIL" in parts:
        parts["UNTIL"] = parts["UNTIL"][:8]
    if parts.get("FREQ") == "DAILY" and "BYDAY" in parts:
        # Every day that is a Monday to Friday: Kevin Tasks has that as a week.
        parts["FREQ"] = "WEEKLY"
    if parts.get("FREQ") == "YEARLY":
        # The first time has the month and the day.
        parts.pop("BYMONTH", None)
        parts.pop("BYMONTHDAY", None)
    _check(parts)
    return parts


def _check(parts):
    """Refuses a rule that Kevin Tasks would refuse."""
    if parts.get("FREQ") not in UNITS:
        raise spec.Invalid("It can repeat by day, week, month or year only.")
    for name, value in parts.items():
        if name not in PARTS or not PARTS[name].fullmatch(value):
            raise spec.Invalid("'repeats' must look like FREQ=WEEKLY;BYDAY=FR.")
    frequency, weekdays = parts["FREQ"], parts.get("BYDAY", "")
    has_number = bool(weekdays) and weekdays[:2] not in WEEKDAYS
    if weekdays and frequency == "YEARLY":
        raise spec.Invalid("Each year it can repeat on one date only.")
    if weekdays and has_number != (frequency == "MONTHLY"):
        raise spec.Invalid("In 'repeats', BYDAY is FR for every week, and 1FR for the "
                           "first Friday of the month.")
    if has_number and ("," in weekdays or "BYMONTHDAY" in parts):
        raise spec.Invalid("In a month it can repeat on one day only.")
    if "BYMONTHDAY" in parts and frequency != "MONTHLY":
        raise spec.Invalid("'BYMONTHDAY' is for a month only.")
    if "UNTIL" in parts and "COUNT" in parts:
        raise spec.Invalid("'repeats' can have UNTIL or COUNT, but not both.")


def write(parts):
    """The rule as Kevin Tasks takes it, or None without a rule."""
    if parts is None:
        return None
    return ";".join("%s=%s" % (name, parts[name]) for name in PARTS if name in parts)


def names_weekdays(parts):
    """Whether the rule itself says the weekday, like "every Friday"."""
    return parts["FREQ"] == "WEEKLY" and "BYDAY" in parts


def first_time(parts, given, now, has_start):
    """The first time by the rule that is still to come. `given` is the model's own
    first time. It counts as the start only when the person named one: for "every
    day at 8 pm" he often takes tomorrow. He can count wrong by a few days."""
    day = now.date()
    if has_start:
        is_by_rule = falls_on(parts, given.date(), given.date())
        start = given.date() if is_by_rule else given.date() - dt.timedelta(days=3)
        day = max(day, start)
    for _ in range(MOST_DAYS_TO_FIRST):
        first = dt.datetime.combine(day, given.time())
        if falls_on(parts, day, given.date()) and first > now:
            if day.strftime("%Y%m%d") > parts.get("UNTIL", "99999999"):
                raise spec.Invalid("It ends before the first time.")
            return first
        day += dt.timedelta(days=1)
    raise spec.Invalid("That rule never comes.")


def falls_on(parts, day, first_given):
    """Whether a day is by the rule. A rule without a day goes by the first one."""
    frequency, weekdays = parts["FREQ"], parts.get("BYDAY", "")
    if frequency == "WEEKLY":
        return CODES[day.weekday()] in (weekdays or CODES[first_given.weekday()]).split(",")
    if frequency == "MONTHLY" and weekdays:
        return _is_that_weekday(day, weekdays[:-2], weekdays[-2:])
    if frequency == "MONTHLY":
        wanted = int(parts.get("BYMONTHDAY", first_given.day))
        if wanted == -1:
            return _is_in_last_days(day, 1)
        return day.day == wanted
    if frequency == "YEARLY":
        return (day.month, day.day) == (first_given.month, first_given.day)
    return True


def _is_that_weekday(day, which, code):
    """Whether a day is the first ("1") or the last ("-1") Friday of its month."""
    if CODES[day.weekday()] != code:
        return False
    if which == "-1":
        return _is_in_last_days(day, 7)
    return (day.day - 1) // 7 + 1 == int(which)


def _is_in_last_days(day, count):
    """Whether a day is one of the last `count` days of its month."""
    return (day + dt.timedelta(days=count)).month != day.month


def describe(parts):
    """"every Friday", "every 2 weeks on Monday and Thursday until 2027-03-01"."""
    unit, interval = UNITS[parts["FREQ"]], int(parts.get("INTERVAL", "1"))
    words = "every %s" % unit if interval == 1 else "every %d %ss" % (interval, unit)
    weekdays, month_day = parts.get("BYDAY", ""), parts.get("BYMONTHDAY")
    if weekdays and parts["FREQ"] == "MONTHLY":
        words += " on the %s %s" % (WHICH[weekdays[:-2]], WEEKDAYS[weekdays[-2:]])
    elif weekdays == WORKDAYS and interval == 1:
        words = "every weekday"
    elif weekdays:
        names = " and ".join(WEEKDAYS[code] for code in weekdays.split(","))
        words = "every " + names if interval == 1 else "%s on %s" % (words, names)
    elif month_day == "-1":
        words += " on the last day"
    elif month_day:
        words += " on day %s" % month_day
    if "UNTIL" in parts:
        end = parts["UNTIL"]
        words += " until %s-%s-%s" % (end[:4], end[4:6], end[6:])
    if "COUNT" in parts:
        words += ", %s times" % parts["COUNT"]
    return words


def say(parts):
    """One more sentence for Kevin, or "" without a rule."""
    return " It repeats %s." % describe(parts) if parts else ""


def describe_rule(rule):
    """Like say(), for a rule that Kevin Tasks sent. The app can know rules that this
    file does not."""
    try:
        return say(read(rule))
    except spec.Invalid:
        return " It repeats."
