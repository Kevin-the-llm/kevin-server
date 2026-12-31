"""proposals.py -- what Kevin wants to do in a person's own calendar or mail.

The model only fills in a form. This file checks it and keeps it. The Kevin
app reads it with the person's own login and does it with that same login, so
no server here can change a calendar or send an email as a person.

What the app may do without a yes is decided in the app: only a change to a
calendar that nobody else sees. An email always waits for a tap.
"""
import datetime as dt
import json
import os
import re
import unicodedata

import people
import store

# Who may ask for what: whole email addresses, comma-separated. Empty = nobody.
CALENDAR_PEOPLE = people.owners_from(os.environ.get("CALENDAR_ACTION_PEOPLE", ""))
MAIL_PEOPLE = people.owners_from(os.environ.get("MAIL_ACTION_PEOPLE", ""))

MAX_OPEN = 5
MAX_TITLE = 200
MAX_MESSAGE = 4000
# Kevin Email's own limit for what its writer gets.
MAX_WHAT_TO_SAY = 2000
MAX_DAYS_AHEAD = 730
HOURS_OPEN = 24
# A phone that died halfway: another try may start after this long. Only for
# events: an email could then go out twice.
STUCK_AFTER = dt.timedelta(minutes=2)
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday",
            "sunday")
SHORT_WEEKDAYS = {"mon": "monday", "tue": "tuesday", "tues": "tuesday",
                  "wed": "wednesday", "thu": "thursday", "thur": "thursday",
                  "thurs": "thursday", "fri": "friday", "sat": "saturday",
                  "sun": "sunday"}
# Words that hold a date, like "January 8", "Jan 8", "the 8th", "the eighth",
# "1/8" or "2027-01-08". "3-4 pm" is a time.
A_DATE = re.compile(
    r"\b(january|february|march|april|may|june|july|august|september|october"
    r"|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec)\b"
    r"|\d(st|nd|rd|th)\b|\bthe \w+(st|nd|rd|th)\b|\d/\d|\d{4}-\d")

# state now -> what the app may make of it
MOVES = {
    store.PROPOSAL_OPEN: ("doing", "dropped"),
    "doing": ("done", "failed", "unclear"),
    "failed": ("doing", "dropped"),
    "done": ("undone",),
}
# Words for a day that is only counted from another day, like "the day after
# Tuesday" or "a week from today". "A week from Tuesday" is still a Tuesday.
A_DAY_COUNTED_FROM = re.compile(
    r"\b(after|before|(day|month)s? from) (next |this |the )*"
    r"(mon|tue|wed|thu|fri|sat|sun)"
    r"|\b(after|before|(day|week|month)s? from) (today|tonight)\b"
    r"|\bafter next\b")
# "Tonight at midnight" is on the next date. The night ends at this hour.
NIGHT_ENDS = 5


class Refused(ValueError):
    """The form is not good. The message is safe to show."""


def clean_line(text, limit):
    """One line without letters that cannot be seen. The joiner stays: some
    emoji need it."""
    kept = []
    for letter in str(text or ""):
        kind = unicodedata.category(letter)
        if kind == "Cc":
            kept.append(" ")
        elif kind != "Cf" or letter == "\u200d":
            kept.append(letter)
    return " ".join("".join(kept).split())[:limit]


def clean_text(text, limit, name):
    """Like clean_line, but it keeps the line breaks. A longer text is refused:
    a cut email would say something else."""
    lines = []
    for line in str(text or "").splitlines():
        lines.append(clean_line(line, None))
    text = "\n".join(lines).strip()
    if not text:
        raise Refused("%s is empty." % name)
    if len(text) > limit:
        raise Refused("%s is longer than %d letters. Make it shorter." % (name, limit))
    return text


def read_time(text, name):
    """"2027-01-05T15:00" or, for a whole day, "2027-01-05". -> (that text in
    its short form, is it a whole day)."""
    text = str(text or "").strip()
    is_whole_day = re.fullmatch(r"\d{4}-\d{2}-\d{2}", text) is not None
    if not is_whole_day and not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:00)?", text):
        raise Refused("%s must look like 2027-01-05T15:00, or 2027-01-05 for a "
                      "whole day." % name)
    try:
        dt.datetime.fromisoformat(text)
    except ValueError:
        raise Refused("%s is not a real date or time." % name) from None
    return text[:16], is_whole_day


def read_day(text, name):
    """"2027-01-05" -> that text, or None when it was left out."""
    text = str(text or "").strip()
    if not text:
        return None
    day, is_whole_day = read_time(text, name)
    if not is_whole_day:
        raise Refused("%s must look like 2027-01-05." % name)
    return day


def read_clock(text, name):
    """"15:00" -> that text, or None when it was left out."""
    text = str(text or "").strip()
    if not text:
        return None
    if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", text):
        raise Refused("%s must look like 15:00." % name)
    return text


def weekday_and_date(day):
    """"2027-01-05" -> "Tuesday, January 5, 2027"."""
    date = dt.date.fromisoformat(day)
    return "%s %d, %d" % (date.strftime("%A, %B"), date.day, date.year)


def corrected(given, right):
    """What Kevin hears when the server changed his date. Without it he often
    still says the wrong one."""
    if not given or given.strip()[:10] == right[:10]:
        return ""
    return (" You counted wrong: %s is not the day they said. The right day is %s. "
            "Say that one." % (given.strip()[:10], weekday_and_date(right[:10])))


def plain_words(said_day):
    """Small letters, single spaces, and no day that they turned down:
    "Tonight,  not tomorrow" -> "tonight, "."""
    said_day = " ".join(said_day.lower().split())
    return re.sub(r"\bnot (on |next |this )*[a-z]+", "", said_day)


def weekday_in(said_day):
    """"next Tuesday at 3" -> "tuesday", or None. In "Friday the 8th" the person
    said the date too, and that counts more. "The day after Tuesday" is not a
    Tuesday, so there the model's own date stays."""
    said_day = plain_words(said_day)
    if A_DATE.search(said_day) or A_DAY_COUNTED_FROM.search(said_day):
        return None
    for word in re.findall(r"[a-z]+", said_day):
        if word in WEEKDAYS:
            return word
        if word in SHORT_WEEKDAYS:
            return SHORT_WEEKDAYS[word]
    return None


def says_today(said_day):
    """"tonight, Tuesday at 7" -> True. "A week from today" and "Friday, not
    today" are other days, and so is "tomorrow, not today"."""
    said_day = plain_words(said_day)
    if A_DATE.search(said_day) or A_DAY_COUNTED_FROM.search(said_day):
        return False
    weekday = weekday_in(said_day)
    if weekday and weekday != WEEKDAYS[store.now().weekday()]:
        return False
    if "tomorrow" in said_day:
        return False
    return re.search(r"\b(today|tonight)\b", said_day) is not None


def is_later_this_night(start, said_day):
    """"tonight at midnight" with tomorrow's date and 00:00 -> True."""
    if "tonight" not in plain_words(said_day) or "T" not in start:
        return False
    begins = dt.datetime.fromisoformat(start)
    tomorrow = store.now().date() + dt.timedelta(days=1)
    return begins.date() == tomorrow and begins.hour < NIGHT_ENDS


def days_to_weekday(start, said_day):
    """How many days to move `start`, so that it falls on today or on the
    weekday that the person said. The model often counts wrong from "next
    Tuesday" to a date. The nearest such day after today wins. 0 = they said
    neither."""
    now = store.now().replace(tzinfo=None)
    today = now.date()
    given = dt.date.fromisoformat(start[:10])
    if says_today(said_day):
        if is_later_this_night(start, said_day):
            return 0
        return (today - given).days
    weekday = weekday_in(said_day)
    if not weekday:
        return 0
    is_that_weekday = WEEKDAYS[given.weekday()] == weekday
    is_over = "T" in start and dt.datetime.fromisoformat(start) <= now
    if (given == today and is_that_weekday and not is_over
            and "next" not in said_day.lower()):
        # "Tuesday at 7", said on a Tuesday morning, can be today.
        return 0
    first_day = today + dt.timedelta(days=1)
    nearest = max(given - dt.timedelta(days=3), first_day)
    days_ahead = (WEEKDAYS.index(weekday) - nearest.weekday()) % 7
    return (nearest + dt.timedelta(days=days_ahead) - given).days


def move_by_days(text, days):
    """"2027-01-05T15:00" and 1 -> "2027-01-06T15:00"."""
    day = dt.date.fromisoformat(text[:10]) + dt.timedelta(days=days)
    return day.isoformat() + text[10:]


def check_new_event(title, start, end, location, said_day=""):
    """The content of an event_add, or Refused. For a whole day, `end` is the
    last day, as people say it."""
    title = clean_line(title, MAX_TITLE)
    if not title:
        raise Refused("The title is empty.")
    start, is_whole_day = read_time(start, "start")
    days = days_to_weekday(start, said_day)
    start = move_by_days(start, days)
    content = {"title": title, "all_day": is_whole_day, "start": start,
               "end": None, "location": clean_line(location, MAX_TITLE)}
    if str(end or "").strip():
        end, ends_with_day = read_time(end, "end")
        content["end"] = move_by_days(end, days)
        if ends_with_day != is_whole_day:
            raise Refused("start and end must both have a time, or neither.")
        if content["end"] < start or (not is_whole_day and content["end"] == start):
            raise Refused("The end is before the start.")
    check_when(start, is_whole_day)
    return content


def check_when(start, is_whole_day):
    """A wrong year is the model's most common mistake with dates."""
    now = store.now().replace(tzinfo=None)
    begins = dt.datetime.fromisoformat(start)
    is_past = begins.date() < now.date() if is_whole_day else begins <= now
    if is_past:
        raise Refused("That time is in the past. Today is %s."
                      % weekday_and_date(now.date().isoformat()))
    if begins > now + dt.timedelta(days=MAX_DAYS_AHEAD):
        raise Refused("That is more than two years away.")


def check_which_event(title, day):
    """The words that name an event, and its day when it is known. The app
    looks it up, because no server here can read a person's calendar."""
    title = clean_line(title, MAX_TITLE)
    if not title:
        raise Refused("The title is empty.")
    return {"title": title, "day": read_day(day, "day")}


def check_move(title, day, new_day, new_time, said_new_day=""):
    """The content of an event_move, or Refused."""
    content = check_which_event(title, day)
    content["new_day"] = read_day(new_day, "new_day")
    content["new_time"] = read_clock(new_time, "new_time")
    names_a_day = weekday_in(said_new_day) or says_today(said_new_day)
    if names_a_day and not content["new_day"]:
        # Only the words came: start at tomorrow, and move to the day they name.
        tomorrow = store.now().date() + dt.timedelta(days=1)
        content["new_day"] = tomorrow.isoformat()
    if not content["new_day"] and not content["new_time"]:
        raise Refused("There is no new day and no new time.")
    if content["new_day"]:
        start = content["new_day"]
        if content["new_time"]:
            start += "T" + content["new_time"]
        days = days_to_weekday(start, said_new_day)
        content["new_day"] = move_by_days(content["new_day"], days)
        check_when(content["new_day"], is_whole_day=True)
    return content


def expires_at(content):
    """When nobody wants it any more: after a day, or when the event starts."""
    latest = store.now() + dt.timedelta(hours=HOURS_OPEN)
    if content.get("all_day", True):
        return latest
    return min(latest, dt.datetime.fromisoformat(content["start"]).astimezone())


def propose(who, kind, content, words):
    """Keeps it, and returns the tool's answer: the form, then plain words."""
    if len(store.open_proposals(who)) >= MAX_OPEN:
        raise Refused("Five things already wait for this person's answer.")
    proposal_id = store.add_proposal(who, kind, content, expires_at(content))
    form = json.dumps({"device": "proposal", "id": proposal_id})
    return "%s\n%s" % (form, words)


def add_event(who, title, start, end="", location="", said_day=""):
    """The answer of the add_event tool, or a refusal that starts with "Not"."""
    try:
        content = check_new_event(title, start, end, location, said_day)
        when = weekday_and_date(content["start"][:10])
        if not content["all_day"]:
            when += " at " + content["start"][11:]
        words = ("You are now adding \"%s\", %s, to this person's calendar. When "
                 "other people see that calendar, a card asks them first. Say in "
                 "one short sentence what you are adding, with this date. Do not "
                 "say that it is done."
                 % (content["title"], when))
        words += corrected(start, content["start"])
        return propose(who, "event_add", content, words)
    except Refused as x:
        return "Not added. %s" % x


def move_event(who, title, day="", new_day="", new_time="", said_new_day=""):
    """The answer of the move_event tool, or a refusal that starts with "Not"."""
    try:
        content = check_move(title, day, new_day, new_time, said_new_day)
        words = looks_for(content, "move")
        if content["new_day"]:
            words += " The new day is %s." % weekday_and_date(content["new_day"])
            words += corrected(new_day, content["new_day"])
        return propose(who, "event_move", content, words)
    except Refused as x:
        return "Not moved. %s" % x


def delete_event(who, title, day=""):
    """The answer of the delete_event tool, or a refusal that starts with
    "Not"."""
    try:
        content = check_which_event(title, day)
        return propose(who, "event_delete", content, looks_for(content, "delete"))
    except Refused as x:
        return "Not deleted. %s" % x


def looks_for(content, action):
    """What Kevin hears after he asked for a move or a delete. The words are
    about him: when they name an app, he says that another app does it."""
    return ("You are now looking for \"%s\" in this person's calendar to %s it. "
            "When several events fit or other people see that calendar, a card "
            "asks them first. Say in one short sentence what you are doing. Do "
            "not say that it is done."
            % (content["title"], action))


EMAIL_WAITS = ("The email waits on a card in this chat. Nothing is sent until "
               "the person taps Send. Ask them to check it.")


def write_email(who, to, subject, message):
    """The answer of the write_email tool, or a refusal that starts with "Not"."""
    try:
        content = {"to": clean_line(to, MAX_TITLE),
                   "subject": clean_line(subject, MAX_TITLE),
                   "message": clean_text(message, MAX_MESSAGE, "message")}
        if not content["to"]:
            raise Refused("Nobody is in 'to'. Ask who gets the email.")
        return propose(who, "email_new", content, EMAIL_WAITS)
    except Refused as x:
        return "Not written. %s" % x


def reply_email(who, sender, about, what_to_say):
    """The answer of the reply_email tool, or a refusal that starts with "Not"."""
    try:
        content = {"sender": clean_line(sender, MAX_TITLE),
                   "about": clean_line(about, MAX_TITLE),
                   "what_to_say": clean_text(what_to_say, MAX_WHAT_TO_SAY, "what_to_say")}
        if not content["sender"] and not content["about"]:
            raise Refused("Ask which email it is: who sent it, or what it is about.")
        return propose(who, "email_reply", content, EMAIL_WAITS)
    except Refused as x:
        return "Not written. %s" % x


def public(proposal):
    """What the app gets."""
    names = ("id", "kind", "state", "content", "result", "created", "expires")
    return {name: proposal[name] for name in names}


def for_app(method, path, who, body=None):
    """(code, answer) for the app's doors under /api/proposals."""
    if method == "GET" and path == "/api/proposals":
        return 200, [public(p) for p in store.open_proposals(who)]
    match = re.fullmatch(r"/api/proposals/([0-9a-f-]{36})", path)
    proposal = store.proposal(who, match.group(1)) if match else None
    if not proposal:
        return 404, {"error": "not found"}
    if method == "GET":
        return 200, public(proposal)
    return move(who, proposal, body)


def move(who, proposal, body):
    """The app says what it is doing, or did. Two phones can ask at once: only
    one gets a 200 for "doing"."""
    wanted = body.get("state") if isinstance(body, dict) else None
    result = body.get("result") if isinstance(body, dict) else None
    if result is not None and not isinstance(result, dict):
        return 400, {"error": "result must be an object"}
    is_stuck = (proposal["kind"].startswith("event_")
                and proposal["state"] == "doing" and wanted == "doing"
                and store.now() - dt.datetime.fromisoformat(proposal["changed"])
                > STUCK_AFTER)
    if wanted not in MOVES.get(proposal["state"], ()) and not is_stuck:
        return 409, {"error": "already " + proposal["state"],
                     "proposal": public(proposal)}
    if not store.move_proposal(who, proposal, wanted, result):
        return 409, {"error": "another phone was first"}
    return 200, public(store.proposal(who, proposal["id"]))
