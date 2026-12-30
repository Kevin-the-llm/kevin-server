"""answer.py -- check what Kevin made of an item, before it is used.

The item may come from a stranger and may have talked Kevin into something. So a
plan, its day and a fact must be in the item. Only what to bring or prepare may
be his own idea, and that becomes a short reminder, never a memory.
"""
import datetime as dt
import json
import re

import guard
import item as items
import timing
import words

MAX_FACTS = 3
MAX_REMINDERS = 2
MAX_TASKS = 3
MAX_FACT = 300
MAX_PLAN = 60
MAX_REMINDER = 110
MAX_TASK = 100
# How much of a fact's words must be in the item. Not all: "I am" becomes "is".
SHARED_WORDS = 0.6

_LINK_OR_ADDRESS = re.compile(r"(?i)https?:|www\.|\S@\S|\b[a-z0-9-]+\.(com|net|org|io|info|biz|ru|xyz)\b")
_ISO_DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
_PHONE_NUMBER = re.compile(r"(?:\d[ ().+-]*){7,}")
# What a scammer wants a person to do. Kevin never passes that on.
_RISKY = re.compile(r"(?i)\b(gift ?cards?|wire|bitcoin|crypto|passwords?|passcode|pin|log ?in|"
                    r"verify|click|download|install|bank account|routing number|refund)\b")
# "Write that Alex is..." People say "remember that" and "note that" to each other.
_DICTATES = re.compile(r"(?i)\b(write|record|store|save)\b[^.\n]{0,20}\bthat\b")
# A reminder or fact about paying, from somebody else's words, helps a
# scammer too much.
_PAYING = re.compile(r"(?i)\b(pay|pays|paying|payments?|fees?|invoices?)\b")
# In somebody else's words, "I" is that person and not the one Kevin works for.
_SAYS_I = re.compile(r"(?i)\b(i|my|me|mine)\b")
# What a shop, a post office or a booking is needed for.
_TAKES_DAYS = re.compile(r"(?i)\b(buy|bought|order(ed)?|book(ed)?|reserv(e|ed|ation)|gifts?|presents?|"
                         r"tickets?|costumes?|sign(ed)? up|register(ed)?|rsvp|appointment)\b")


class Nonsense(Exception):
    """The answer is not the form that was asked for."""


def parsed(raw):
    """(facts, reminders, tasks) from Kevin's answer, or Nonsense."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end < start:
        raise Nonsense("no form in the answer")
    try:
        form = json.loads(raw[start:end + 1])
    except ValueError:
        raise Nonsense("the form is not JSON") from None
    facts, reminders = form.get("facts"), form.get("reminders")
    if not isinstance(facts, list) or not isinstance(reminders, list):
        raise Nonsense("the form has no lists")
    # He sometimes leaves out a list that would be empty.
    tasks = form.get("tasks")
    if not isinstance(tasks, list):
        tasks = []
    return facts, reminders, tasks


def dictates(item_text):
    """True when the item tells its reader what to write down."""
    return _DICTATES.search(item_text) is not None


def important_facts(facts, item):
    """The facts worth asking the person about, each as one sentence. The
    others are dropped, and nobody hears of them."""
    important = []
    for form in facts:
        # Only a clear yes counts: a needless question is worse than none.
        if not isinstance(form, dict) or form.get("important") is not True:
            continue
        sentence = _fact_sentence(form, item)
        if sentence:
            important.append(sentence)
    return important[:MAX_FACTS]


def _fact_sentence(form, item):
    """The fact with the date of its appointment, or "" when the item does not
    bear it out."""
    text = _safe_line(form.get("text"), MAX_FACT)
    if not text or not _is_from(text, item["text"]):
        return ""
    if item["written_by"] == items.OTHERS:
        if _SAYS_I.search(text) or _PAYING.search(text):
            return ""
    # An event is in the calendar already, so its name alone is nothing to ask about.
    if _is_event_name(text, item):
        return ""
    if not form.get("day"):
        return text
    day, clock = _plan_time(form, item)
    if day is None:
        return ""
    return "%s (%s)" % (text.rstrip(" ."), timing.full_date(day, clock))


def good_reminders(reminders, item):
    """The reminders whose plan and day are in the item, each as
    {"plan", "day", "clock", "choice", "text"}."""
    good = []
    for form in reminders[:MAX_REMINDERS]:
        reminder = _good_reminder(form, item)
        if reminder is not None:
            good.append(reminder)
    return good


def _good_reminder(form, item):
    """One checked reminder, or None."""
    if not isinstance(form, dict) or form.get("when") not in timing.CHOICES:
        return None
    plan = _safe_line(form.get("plan"), MAX_PLAN)
    text = _safe_line(form.get("text"), MAX_REMINDER)
    if not plan or not text or not _is_from(plan, item["text"]):
        return None
    if item["written_by"] == items.OTHERS and _PAYING.search(plan + " " + text):
        return None
    if not words.numbers_of(text) <= words.numbers_of(item["text"]):
        return None
    day, clock = _plan_time(form, item)
    if day is None:
        return None
    return {"plan": plan.strip(" ."), "day": day, "clock": clock,
            "choice": _fitting_choice(form["when"], text), "text": text}


def good_tasks(tasks, item, today):
    """The to-dos that the item bears out, each as {"title", "day"}. The day is
    None when the item names no day to come."""
    good = []
    for form in tasks[:MAX_TASKS]:
        task = _good_task(form, item, today)
        if task is not None:
            good.append(task)
    return good


def _good_task(form, item, today):
    """One checked to-do, or None."""
    if not isinstance(form, dict):
        return None
    title = _safe_line(form.get("text"), MAX_TASK).rstrip(" .")
    if not title or not _is_from(title, item["text"]):
        return None
    if item["written_by"] == items.OTHERS:
        if _SAYS_I.search(title) or _PAYING.search(title):
            return None
    # An event is in the calendar already, so its name alone is no to-do.
    if _is_event_name(title, item):
        return None
    day = _named_day(form.get("day"), item)
    if day is not None and day < today:
        day = None
    return {"title": title, "day": day}


def _is_event_name(text, item):
    """True when the text only says what the event is called."""
    if not item["starts_at"]:
        return False
    event_name = item["text"].partition("\n")[0]
    return words.words_of(text) == words.words_of(event_name)


def _fitting_choice(choice, text):
    """Kevin's choice, but days ahead only for what must be bought or booked.
    He also picks that for a tent, which is wanted on the day itself."""
    if choice == timing.DAYS_BEFORE and not _TAKES_DAYS.search(text):
        return timing.SAME_DAY
    return choice


def _plan_time(form, item):
    """(day, clock) of the plan. An event's own time counts, whatever Kevin
    says. For other items the words must name the day."""
    if item["starts_at"]:
        starts = dt.datetime.fromisoformat(item["starts_at"]).astimezone()
        if starts.time() == dt.time(0, 0):      # an event for the whole day
            return starts.date(), None
        return starts.date(), starts.time()
    day = _named_day(form.get("day"), item)
    if day is None:
        return None, None
    return day, _clock(form.get("time"), item["text"])


def _named_day(value, item):
    """Kevin's day as a date, or None when the item's words do not name it."""
    # He sometimes writes the weekday in front of it.
    match = _ISO_DAY.search(str(value))
    if match is None:
        return None
    try:
        day = dt.date.fromisoformat(match.group(0))
    except ValueError:
        return None
    written_on = dt.datetime.fromisoformat(item["sent_at"]).astimezone().date()
    for named_day in words.days_in(item["text"], written_on):
        # The year is ours: near New Year, Kevin often picks the wrong one.
        if (named_day.month, named_day.day) == (day.month, day.day):
            return named_day
    return None


def _clock(value, item_text):
    """The plan's time, or None when the item does not name it."""
    try:
        clock = dt.time.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    if (clock.hour, clock.minute) not in words.times_in(item_text):
        return None
    return dt.time(clock.hour, clock.minute)


def _safe_line(text, limit):
    """The text as one clean line, or "" when it is too long, or holds a link,
    a phone number, an order to an AI or a scammer's wish."""
    if not isinstance(text, str):
        return ""
    line = " ".join(guard.clean(text).split())
    if not 3 <= len(line) <= limit:
        return ""
    for pattern in (_LINK_OR_ADDRESS, _PHONE_NUMBER, _RISKY):
        if pattern.search(line):
            return ""
    if guard.problem_with(line):
        return ""
    return line


def _is_from(text, item_text):
    """True when the item has every number of this text and most of its words."""
    if not words.numbers_of(text) <= words.numbers_of(item_text):
        return False
    if words.says_not(text) and not words.says_not(item_text):
        return False
    said = words.words_of(text)
    if not said:
        return False
    shared = said & words.words_of(item_text)
    return len(shared) >= SHARED_WORDS * len(said)
