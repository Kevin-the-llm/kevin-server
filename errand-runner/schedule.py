"""schedule.py -- on which weekdays and at what time a routine runs."""
import datetime as dt

import clock

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
            "Sunday")


def read_weekdays(names):
    """The full weekday names in the order of the week, or None when one is not
    a weekday. No names means every day."""
    if not isinstance(names, list):
        return None
    wanted = set()
    for name in names:
        day = str(name).strip().capitalize()
        if day not in WEEKDAYS:
            return None
        wanted.add(day)
    if not wanted:
        return list(WEEKDAYS)
    return [day for day in WEEKDAYS if day in wanted]


def read_time(text):
    """The time as "17:00", or None when it is not a time."""
    found = clock.parse_time(text)
    if found is None:
        return None
    return "%02d:%02d" % found


def next_time(weekdays, time, after):
    """The first moment after `after` that is on one of the weekdays at `time`,
    in the house's time zone."""
    today = after.astimezone().date()
    clock_time = dt.time.fromisoformat(time)
    # Eight days: today's time can be over, and then only the same weekday is left.
    for days_ahead in range(8):
        day = today + dt.timedelta(days=days_ahead)
        # Per day, because the clocks can change in between.
        moment = dt.datetime.combine(day, clock_time).astimezone()
        if WEEKDAYS[day.weekday()] in weekdays and moment > after:
            return moment
    raise ValueError("no weekday to run on")


def describe(weekdays, time):
    """Like "Every Sunday at 5:00 PM"."""
    if len(weekdays) == len(WEEKDAYS):
        days = "day"
    elif weekdays == list(WEEKDAYS[:5]):
        days = "weekday"
    else:
        days = " and ".join(weekdays)
        if len(weekdays) > 2:
            days = "%s and %s" % (", ".join(weekdays[:-1]), weekdays[-1])
    moment = dt.time.fromisoformat(time)
    half = "AM" if moment.hour < 12 else "PM"
    return "Every %s at %d:%02d %s" % (days, moment.hour % 12 or 12, moment.minute, half)
