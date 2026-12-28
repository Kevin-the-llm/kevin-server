"""summary.py -- one short message in the morning, with what the day holds.

When: once a day for each person, when their quiet hours end. A person with no
quiet hours gets it at SUMMARY_HOUR (6). If the runner was down for hours, there
is no summary that day: a "good morning" in the evening helps nobody.

What: the weather, today's plans and today's reminders in the order of the
day, then what comes up soon. With nothing to say, nothing is sent, and the
weather alone counts only when it rains or freezes.

Python writes every line. No model is asked, so nothing in a plan's title can
change what the summary says.

Who gets what: the errand owners also get the household's things (Kevin's own
calendar and to-do list, dated household memories, the add-ons). Everybody
else with a reminder or a plan today gets only their own. With Kevin Tasks, each
person gets their own to-dos of today and the late ones in place of that list.
"""
import datetime as dt
import json
import os
import traceback
import urllib.request

import addons
import ha
import nudges
import push
import reminders
import store
import tasks
import worker

# How late a summary may still come, for example after a restart.
LATEST = dt.timedelta(hours=3)
MOST_LINES = 8
MOST_LETTERS = 120
MADE = "summary-made"

# Kevin Calendar's own service in the cluster. Unset: no plans from there.
CALENDAR_URL = os.environ.get("CALENDAR_URL", "").rstrip("/")
MAX_ANSWER_BYTES = 1024 * 1024


def morning_of(person, now):
    """When this person's summary is due today."""
    quiet_from, quiet_to, _own = push.hours_for(person)
    hour = nudges.MORNING_HOUR if quiet_from == quiet_to else quiet_to
    return now.replace(hour=hour, minute=0, second=0, microsecond=0)


def is_due(person, now):
    """True when it is this person's morning and they had no summary yet."""
    morning = morning_of(person, now)
    if not morning <= now <= morning + LATEST:
        return False
    last = store.last_of(MADE, person)
    return last is None or dt.datetime.fromisoformat(last) < morning


def run(owners, now=None):
    """Log a summary for each person whose morning it is. push.py sends it.
    Returns how many were made."""
    now = now or store.now()
    owners = set(owners)
    due_people = [person for person in sorted(owners | store.people_with_reminders())
                  if is_due(person, now)]
    if not due_people:
        return 0
    house = household(now) if owners & set(due_people) else []
    made = 0
    for person in due_people:
        # A system row: a person's own activity never shows it. It comes first,
        # so a summary that fails is not tried again every minute.
        store.log("system", MADE, person, t=now)
        shared = nudges.for_owner(house, person) if person in owners else []
        try:
            text = write(person, now, shared)
        except Exception:  # noqa: BLE001 -- the others still get theirs
            traceback.print_exc()
            continue
        if text:
            store.log(person, "nudge", text, t=now)
            made += 1
    return made


def household(now):
    """What every errand owner may see, as nudge candidates. Plans of today
    have a "start"."""
    end_of_day = now.replace(hour=23, minute=59, second=59)
    found = [plan(event.get("summary"), event.get("start"), now)
             for event in _safely(lambda: ha.events(now, end_of_day))]
    found = [candidate for candidate in found if candidate]
    todos = [] if tasks.is_on() else _safely(ha.todos)
    found += nudges.candidates(now, [], [], todos,
                               _safely(worker.household_facts))
    return found + addons.nudge_candidates(now, None)


def write(person, now, shared):
    """This person's summary, or "" when there is nothing to say."""
    plans = [candidate for candidate in shared if "start" in candidate]
    plans += own_plans(person, now) + own_reminders(person, now)
    plans += own_tasks(person, now)
    plans.sort(key=lambda candidate: candidate["start"])
    coming = [candidate for candidate in shared if "start" not in candidate]
    coming += nudges.candidates(now, [], [], [],
                                _safely(lambda: worker.personal_facts(person)))
    told = store.told(person)
    coming = [candidate for candidate in coming if candidate["key"] not in told]
    weather, is_weather_news = weather_lines(_safely(worker.World(person).forecast), now)

    muted = store.mutes(person)
    things = _without_muted(plans + coming, muted)
    weather = _without_muted(weather, muted)
    if not things and not (weather and is_weather_news):
        return ""
    shown, count_left = _short(weather + things)
    # Told here: the urgent nudges do not say the same thing again.
    for candidate in shown:
        if "key" in candidate:
            store.remember_told(person, candidate["key"])
    lines = [candidate["text"] for candidate in shown]
    if count_left:
        lines.append("And %d more." % count_left)
    return "\n".join(lines)


def plan(title, start, now):
    """One of today's plans as a candidate, or None when its time is odd or
    it started before today."""
    try:
        starts_at = dt.datetime.fromisoformat(str(start))
    except ValueError:
        return None
    is_all_day = len(str(start)) == len("2026-01-31")
    if starts_at.tzinfo is None:
        starts_at = starts_at.replace(tzinfo=now.tzinfo)
    starts_at = starts_at.astimezone(now.tzinfo)
    if starts_at.date() != now.date():
        return None
    when = "All day" if is_all_day else clock_words(starts_at)
    # The same key as in nudges.candidates: a plan is told once.
    return {"key": "event|%s|%s" % (title, start), "start": starts_at,
            "text": "%s: %s" % (when, _one_line(title or "a plan"))}


def own_plans(person, now):
    """Today's plans in this person's Kevin Calendar. The calendar gives none
    until they turn on Kevin's memory there."""
    secret = os.environ.get("MCP_TRUSTED_SECRET", "")
    if not CALENDAR_URL or not secret:
        return []
    answers = _safely(lambda: _ask_calendar(person, now, secret))
    found = [plan(answer.get("title"), answer.get("start"), now) for answer in answers]
    return [candidate for candidate in found if candidate]


def _ask_calendar(person, now, secret):
    """The person's plans for today, as Kevin Calendar answers them."""
    request = urllib.request.Request(
        "%s/v1/service/plans?day=%s" % (CALENDAR_URL, now.date().isoformat()),
        headers={"X-MCP-Secret": secret, "X-User-Email": person})
    # The address is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(request, timeout=20) as response:
        plans = json.loads(response.read(MAX_ANSWER_BYTES))["plans"]
    if not isinstance(plans, list):
        return []
    return [answer for answer in plans if isinstance(answer, dict)]


def own_tasks(person, now):
    """Today's to-dos in this person's Kevin Tasks, and the late ones on one line."""
    if not tasks.is_on():
        return []
    start_of_day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    found = []
    late = _readable_tasks(lambda: tasks.list_late(person), start_of_day)
    if late:
        titles = ", ".join(title for title, _starts_at in late)
        found.append({"start": start_of_day, "text": "Late: %s" % _one_line(titles)})
    for title, starts_at in _readable_tasks(lambda: tasks.list_open(person, now.date()),
                                            start_of_day):
        when = "To do today" if starts_at is None else clock_words(starts_at)
        found.append({"start": starts_at or start_of_day, "text": "%s: %s" % (when, title)})
    return found


def _readable_tasks(read, start_of_day):
    """(title, start) of each task. The start is None for one without a time.
    An odd task is left out, so that it can't cost the person the whole summary."""
    found = []
    for task in _safely(read):
        try:
            title = _one_line(task["title"])
            starts_at = None
            if task["time"]:
                time = dt.time.fromisoformat(task["time"])
                starts_at = start_of_day.replace(hour=time.hour, minute=time.minute)
        except (KeyError, TypeError, ValueError):
            continue
        found.append((title, starts_at))
    return found


def own_reminders(person, now):
    """The reminders that ring later today. They have no key: they ring too."""
    found = []
    for reminder in reminders.for_phone(person, now):
        rings_at = dt.datetime.fromisoformat(reminder["at"]).astimezone(now.tzinfo)
        if rings_at <= now or rings_at.date() != now.date():
            continue
        found.append({"start": rings_at,
                      "text": "%s: reminder, %s" % (clock_words(rings_at),
                                                    _one_line(reminder["text"]))})
    return found


def weather_lines(periods, now):
    """(candidates, is_news): the first part of the day, and rain or frost
    later on. It is news when it rains or freezes."""
    if not periods:
        return [], False
    warnings = nudges.candidates(now, [], periods[:2], [], [])
    first = periods[0]
    name = first.get("name") or "Today"
    parts = [str(first.get("shortForecast") or "").strip()]
    if first.get("temperature") is not None:
        parts.append("%s degrees" % first["temperature"])
    words = ", ".join(part for part in parts if part)
    lines = [{"text": "%s: %s" % (name, words)}] if words else []
    # The weather comes each day, so it is never marked as told.
    lines += [{"text": warning["text"]} for warning in warnings]
    return lines, bool(warnings)


def clock_words(moment):
    """ "4 PM" or "4:30 PM"."""
    hour = moment.hour % 12 or 12
    half = "AM" if moment.hour < 12 else "PM"
    if moment.minute:
        return "%d:%02d %s" % (hour, moment.minute, half)
    return "%d %s" % (hour, half)


def _without_muted(candidates, muted):
    """The candidates that hold no word this person muted."""
    kept = []
    for candidate in candidates:
        words = candidate["text"].lower()
        if not any(word in words for word in muted):
            kept.append(candidate)
    return kept


def _short(candidates):
    """(shown, count left out): each line once, MOST_LINES at most."""
    different = {}
    for candidate in candidates:
        different.setdefault(candidate["text"], candidate)
    different = list(different.values())
    return different[:MOST_LINES], max(len(different) - MOST_LINES, 0)


def _one_line(words):
    """Somebody else's words, short and on one line."""
    return " ".join(str(words).split())[:MOST_LETTERS]


def _safely(read):
    """What a source gives, or nothing when it is down."""
    try:
        return read() or []
    except Exception:  # noqa: BLE001 -- one source that is down adds nothing
        return []
