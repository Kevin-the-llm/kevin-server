"""plans.py -- what one person has on one day, when they ask Kevin in the chat.

It looks in four places: their Kevin Calendar, Kevin's own calendar in Home
Assistant (owners only), their reminders, and their memories with that date. With
Kevin Tasks, the to-dos with a time count as reminders.

A memory that still waits for the person's yes can hold somebody else's words,
so the chat model only learns that there is one.
"""
import datetime as dt
import json
import os
import urllib.parse
import urllib.request

import ha
import reminders
import tasks
import worker

# Kevin Calendar's own service in the cluster. Unset: no plans from there.
CALENDAR_URL = os.environ.get("CALENDAR_URL", "").rstrip("/")
MAX_ANSWER_BYTES = 1024 * 1024
MAX_LETTERS = 200
MOST_LISTED = 30

CALENDAR_IS_AWAY = ("The calendar did not answer, so plans can be missing. Tell the "
                    "person that.")
TASKS_ARE_AWAY = ("The to-do list did not answer, so reminders can be missing. Tell the "
                  "person that.")
MEMORY_IS_AWAY = "The memories did not answer, so plans can be missing. Tell the person that."
# Kevin Calendar gives the same empty answer for "no plans" and "not allowed".
NOTHING_FOUND = ("Nothing found for %s. Only if the person says that a plan is missing: you see "
                 "their calendar only while \"Kevin's memory\" is on in Kevin Calendar, and plans "
                 "from texts only from the chats they switched on in Kevin Texts.")
WAITING = ("Found but not confirmed: %d for this day. Tell the person to open the Memories "
           "page in Kevin's settings, where it waits for their yes.")


def ask_calendar(person, day):
    """The plans of one day in this person's Kevin Calendar, each with "title"
    and "start". Raises OSError or ValueError when the calendar is away."""
    secret = os.environ.get("MCP_TRUSTED_SECRET", "")
    if not CALENDAR_URL or not secret:
        return []
    query = urllib.parse.urlencode({"day": day.isoformat()})
    answer = _get("%s/v1/service/plans?%s" % (CALENDAR_URL, query), person, secret)
    found = answer.get("plans") if isinstance(answer, dict) else None
    if not isinstance(found, list):
        return []
    return [plan for plan in found if isinstance(plan, dict)]


def look_at_day(person, day, now, is_owner):
    """(lines, waiting count, problems): what this person has on one day, how many
    memories for it wait for their yes, and a sentence for each service that is
    away."""
    lines, problems = [], []
    try:
        lines += _event_lines(ask_calendar(person, day), "title", now)
    except (OSError, ValueError):
        problems.append(CALENDAR_IS_AWAY)
    if is_owner:
        for line in _house_lines(day, now):
            if line not in lines:
                lines.append(line)
    lines += _reminder_lines(person, day, now)
    if tasks.is_on():
        try:
            lines += _task_reminder_lines(person, day)
        except tasks.Unavailable:
            problems.append(TASKS_ARE_AWAY)

    waiting_count = 0
    try:
        for memory in _memories_on(person, day):
            if memory.get("state") == "saved":
                lines.append("- From their memories: %s" % _one_line(memory["content"]))
            else:
                waiting_count += 1
    except (OSError, ValueError):
        problems.append(MEMORY_IS_AWAY)
    return lines, waiting_count, problems


def describe_day(person, day, now, is_owner):
    """What the chat model reads about one day of this person."""
    lines, waiting_count, problems = look_at_day(person, day, now, is_owner)
    said = lines[:MOST_LISTED]
    if len(lines) > MOST_LISTED:
        said.append("And %d more." % (len(lines) - MOST_LISTED))
    if said:
        said.insert(0, "%s:" % day.strftime("%A %Y-%m-%d"))
    if waiting_count:
        said.append(WAITING % waiting_count)
    said += problems
    return "\n".join(said) or NOTHING_FOUND % day.isoformat()


def _house_lines(day, now):
    """The events in Kevin's own calendar. Many houses have none, so a failure
    is not worth a word."""
    start = dt.datetime.combine(day, dt.time(0, 0), tzinfo=now.tzinfo)
    try:
        events = ha.events(start, start + dt.timedelta(days=1))
    except Exception:  # noqa: BLE001 -- the other places still count
        return []
    return _event_lines(events, "summary", now)


def _event_lines(events, title_key, now):
    """One line for each event, like "- 16:00 Camping"."""
    lines = []
    for event in events:
        title = _one_line(event.get(title_key) or "a plan")
        lines.append("- %s %s" % (_spoken_start(event.get("start"), now), title))
    return lines


def _spoken_start(start, now):
    """The clock time of an event, or "all day"."""
    start = str(start)
    if len(start) == len("2026-01-31"):
        return "all day"
    try:
        starts_at = dt.datetime.fromisoformat(start)
    except ValueError:
        return "(time not known)"
    if starts_at.tzinfo is not None:
        starts_at = starts_at.astimezone(now.tzinfo)
    return starts_at.strftime("%H:%M")


def _reminder_lines(person, day, now):
    """The reminders that ring on that day."""
    lines = []
    for reminder in reminders.on_day(person, day, now.tzinfo):
        rings_at = dt.datetime.fromisoformat(reminder["at"]).astimezone(now.tzinfo)
        lines.append("- %s reminder: %s" % (rings_at.strftime("%H:%M"),
                                            _one_line(reminder["text"])))
    return lines


def _task_reminder_lines(person, day):
    """The open to-dos with a time on that day."""
    return ["- %s reminder: %s" % (task["time"], _one_line(task["title"]))
            for task in tasks.list_with_time(person, day, day)]


def _memories_on(person, day):
    """This person's own memories that name the day, waiting ones too."""
    secret = os.environ.get("MCP_TRUSTED_SECRET", "")
    if not worker.MEMORY_URL or not secret:
        return []
    address = worker.MEMORY_URL.removesuffix("/mcp") + "/memories"
    memories = _get(address, person, secret)
    if not isinstance(memories, list):
        return []
    # The inbox writes a plan's date like this (inbox/timing.py, full_date).
    date_words = "%s %d, %d" % (day.strftime("%B"), day.day, day.year)
    found = []
    for memory in memories:
        if isinstance(memory, dict) and date_words in str(memory.get("content")):
            found.append(memory)
    return found


def _get(address, person, secret):
    """The JSON answer of one of Kevin's services, asked for one person."""
    request = urllib.request.Request(
        address, headers={"X-MCP-Secret": secret, "X-User-Email": person})
    # The address is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read(MAX_ANSWER_BYTES))


def _one_line(text):
    """The words on one line: a title can come from another person."""
    return " ".join(str(text).split())[:MAX_LETTERS]
