"""timing.py -- when a reminder rings, and how it names the day.

Kevin only picks one of the CHOICES. The exact time is worked out here.
"""
import datetime as dt
import re

SAME_DAY, EVENING_BEFORE, DAYS_BEFORE = "same_day", "evening_before", "days_before"
CHOICES = (SAME_DAY, EVENING_BEFORE, DAYS_BEFORE)

HOURS_AHEAD = dt.timedelta(hours=6)     # a plan at 4 PM rings at 10 AM
MORNING_HOUR = 8                        # a plan that names no hour
EVENING_HOUR = 18
DAYS_AHEAD = 3                          # enough to buy or book something
SHORT_NOTICE = dt.timedelta(minutes=10)
# With less time than this, a reminder to get ready is only noise.
TOO_LATE = dt.timedelta(minutes=30)


def ring_time(choice, day, clock, now, quiet):
    """When to ring for a plan on `day` at `clock` (a time, or None when it
    names none), or None when it is too late. `quiet` = (from hour, to hour)."""
    starts = _local(day, clock or dt.time(23, 59))
    if starts - now < TOO_LATE:
        return None
    if choice == DAYS_BEFORE:
        at = _local(day - dt.timedelta(days=DAYS_AHEAD), dt.time(EVENING_HOUR))
    elif choice == EVENING_BEFORE:
        at = _local(day - dt.timedelta(days=1), dt.time(EVENING_HOUR))
    elif clock is None:
        at = _local(day, dt.time(MORNING_HOUR))
    else:
        at = starts - HOURS_AHEAD
    if at < now + SHORT_NOTICE:
        at = now + SHORT_NOTICE
    return _outside_quiet(at, starts, now, quiet)


def _local(day, clock):
    """That moment in the house's own time zone."""
    return dt.datetime.combine(day, clock).astimezone()


def _outside_quiet(at, starts, now, quiet):
    """Move a time in quiet hours to their end. When the plan starts by then,
    move it to an hour before they begin. None when neither works."""
    quiet_from, quiet_to = quiet
    if not _is_quiet(at.hour, quiet_from, quiet_to):
        return at
    morning = _local(at.date(), dt.time(quiet_to))
    if morning <= at:
        morning = _local(at.date() + dt.timedelta(days=1), dt.time(quiet_to))
    if starts - morning >= TOO_LATE:
        return morning
    evening = _local(at.date(), dt.time(quiet_from))
    if evening > at:
        evening = _local(at.date() - dt.timedelta(days=1), dt.time(quiet_from))
    evening -= dt.timedelta(hours=1)
    if evening > now and not _is_quiet(evening.hour, quiet_from, quiet_to):
        return evening
    return None


def _is_quiet(hour, quiet_from, quiet_to):
    """True from `quiet_from` up to `quiet_to`, also past midnight."""
    if quiet_from <= quiet_to:
        return quiet_from <= hour < quiet_to
    return hour >= quiet_from or hour < quiet_to


def sentence(plan, day, clock, rings_at, text):
    """The reminder: "Camping is at 4 PM today. Do you have your tent?" """
    days_left = (day - rings_at.date()).days
    if days_left == 0:
        day_name = "today"
    elif days_left == 1:
        day_name = "tomorrow"
    elif days_left < 7:
        day_name = "on " + day.strftime("%A")
    else:
        day_name = "on %s %d" % (day.strftime("%B"), day.day)
    if clock is None:
        return "%s is %s. %s" % (plan, day_name, text)
    return "%s is at %s %s. %s" % (plan, _spoken(clock), day_name, text)


def full_date(day, clock):
    """Like "Tuesday, January 12, 2027, 3 PM". With the year, because a memory
    is read long after it was made."""
    date = "%s %d, %d" % (day.strftime("%A, %B"), day.day, day.year)
    if clock is None:
        return date
    return "%s, %s" % (date, _spoken(clock))


# What full_date writes, at the end of a fact and in brackets.
_FULL_DATE = re.compile(r" \([A-Z][a-z]+day, ([A-Z][a-z]+ \d{1,2}, \d{4})(?:, ([^)]+))?\)$")


def date_in(fact):
    """(day like "2027-01-12", time like "3 PM") that a fact ends with. Each is
    "" when it has none."""
    match = _FULL_DATE.search(fact)
    if match is None:
        return "", ""
    day = dt.datetime.strptime(match.group(1), "%B %d, %Y").date()
    return day.isoformat(), match.group(2) or ""


def without_date(fact):
    """The fact without the date it ends with."""
    return _FULL_DATE.sub("", fact)


def _spoken(clock):
    """16:00 -> "4 PM", 16:30 -> "4:30 PM"."""
    half = "AM"
    if clock.hour >= 12:
        half = "PM"
    hour = clock.hour % 12 or 12
    if clock.minute:
        return "%d:%02d %s" % (hour, clock.minute, half)
    return "%d %s" % (hour, half)
