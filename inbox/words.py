"""words.py -- what a text itself says: its days, times, numbers and words.

Kevin's answer is only used where the item bears it out (answer.py). These
functions read the item without a model, so that the check can disagree with him.
"""
import datetime as dt
import re

WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
SMALL_WORDS = frozenset(
    "about after also and are been before but can does for from had has have her his into "
    "its just not our out she that the their them then there they this was were what when "
    "will with you your".split())

_NOT = re.compile(r"(?i)\b(not|no|never|none|nobody|without|stopped|longer|anymore)\b|n['\u2019]t\b")
_ISO_DATE = re.compile(r"\b(20\d\d)-(\d\d)-(\d\d)\b")
_SLASH_DATE = re.compile(r"(?<![\d/])(\d{1,2})/(\d{1,2})(?:/(\d{4}|\d{2}))?(?![\d/])")
_MONTH = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_MONTH_THEN_DAY = re.compile(r"\b" + _MONTH + r"\s+(\d{1,2})(?!\d)")
_DAY_THEN_MONTH = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?" + _MONTH + r"\b")
_WEEKDAY = re.compile(r"\b(mon|tues?|wed(?:nes)?|thu(?:rs?)?|fri|sat(?:ur)?|sun)(?:day)?s?\b")
_CLOCK_TIME = re.compile(r"(?<![\d:/.$])(\d{1,2})(?::(\d\d))?\s*([ap])\.?m\b")
_PLAIN_TIME = re.compile(r"(?<![\d:/.$])(\d{1,2}):(\d\d)(?![\d:])(?!\s*[ap]\.?m\b)")
_AT_HOUR = re.compile(r"\b(?:at|by|around|until|from)\s+(\d{1,2})(?![\d:/])")


def words_of(text):
    """The words that carry meaning, lower case, cut to their first five
    letters so that "camping" and "camps" are alike."""
    found = set()
    for word in re.findall(r"[^\W\d_]{3,}", text.lower()):
        if word not in SMALL_WORDS:
            found.add(word[:5])
    return found


def says_not(text):
    """True when the text holds a word that turns its meaning around."""
    return _NOT.search(text) is not None


def numbers_of(text):
    """Every number in the text, as it is written."""
    return set(re.findall(r"\d+", text))


def times_in(text):
    """The (hour, minute) times a text can mean. "At 5" can be 5 AM or 5 PM."""
    text = text.lower()
    found = set()
    for hour_text, minute_text, half in _CLOCK_TIME.findall(text):
        hour = int(hour_text) % 12
        if half == "p":
            hour += 12
        found.add((hour, int(minute_text or 0)))
    for hour_text, minute_text in _PLAIN_TIME.findall(text):
        _add_both_halves(found, int(hour_text), int(minute_text))
    for hour_text in _AT_HOUR.findall(text):
        _add_both_halves(found, int(hour_text), 0)
    if "noon" in text:
        found.add((12, 0))
    return found


def _add_both_halves(found, hour, minute):
    """Add a time without AM or PM, and its other half of the day."""
    if hour > 23 or minute > 59:
        return
    found.add((hour, minute))
    if 1 <= hour <= 11:
        found.add((hour + 12, minute))


def days_in(text, written_on):
    """The dates a text can mean, seen from the day it was written."""
    text = text.lower()
    found = set()
    for year, month, day in _ISO_DATE.findall(text):
        _add_date(found, int(year), int(month), int(day))
    for month, day, year in _SLASH_DATE.findall(text):
        if len(year) == 2:
            year = "20" + year
        _add_month_day(found, int(month), int(day), written_on, year)
    for month_name, day in _MONTH_THEN_DAY.findall(text):
        _add_month_day(found, MONTHS.index(month_name) + 1, int(day), written_on)
    for day, month_name in _DAY_THEN_MONTH.findall(text):
        _add_month_day(found, MONTHS.index(month_name) + 1, int(day), written_on)
    for name in _WEEKDAY.findall(text):
        _add_weekday(found, name, written_on)
    if re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", text):
        found.add(written_on)
    if re.search(r"\b(tomorrow|tmrw)\b", text):
        found.add(written_on + dt.timedelta(days=1))
    if "weekend" in text:
        _add_weekday(found, "sat", written_on)
        _add_weekday(found, "sun", written_on)
    return found


def _add_weekday(found, name, written_on):
    """Add the coming day of that name, and the one a week later: people do
    not agree on which one "next Friday" is."""
    for number, weekday in enumerate(WEEKDAYS):
        if weekday.startswith(name[:3]):
            days_ahead = (number - written_on.weekday()) % 7
            found.add(written_on + dt.timedelta(days=days_ahead))
            found.add(written_on + dt.timedelta(days=days_ahead + 7))


def _add_month_day(found, month, day, written_on, year=""):
    """Add a date. Without a year, it is the next one with that month and day."""
    if year:
        _add_date(found, int(year), month, day)
        return
    this_year = set()
    _add_date(this_year, written_on.year, month, day)
    for date in this_year:
        if date >= written_on:
            found.add(date)
            return
    _add_date(found, written_on.year + 1, month, day)


def _add_date(found, year, month, day):
    """Add the date, if there is such a day."""
    try:
        found.add(dt.date(year, month, day))
    except ValueError:
        pass
