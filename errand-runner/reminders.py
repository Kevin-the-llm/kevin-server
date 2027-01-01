"""reminders.py -- the reminders a person's phone needs to ring by itself.

The phone reads this list and sets its own alarms, so a reminder rings at its
minute, also when the phone is away from home by then.
"""
import datetime as dt

import re

import proposals
import push
import spec
import store

# The phone asks again long before a week has passed.
AHEAD = dt.timedelta(days=7)
# As long as ntfy keeps a message. A phone that was off still shows these.
BEHIND = dt.timedelta(hours=12)
# Kevin's own reminders: a trip can be planned long ahead, and they do not
# use up the room for what the person asks for.
MAX_DAYS_BY_KEVIN = 400
MAX_LIVE_BY_KEVIN = 200
# Words with a time and no day, like "at 5 pm", "17:30" or "noon".
ONLY_A_TIME = re.compile(
    r"(at )?(\d{1,2}(:\d{2})?( ?[ap]\.?m\.?)?( o'clock)?|noon|midnight)")


def on_said_day(params, said_day):
    """(the form, what Kevin must hear about its day). The model often counts wrong
    from "next Tuesday" to a date, so the date comes from the person's own words."""
    if not isinstance(params, dict):
        return params, ""
    rings_at = spec.read_when(params.get("at"), "at")
    given = rings_at.replace(tzinfo=None).isoformat(timespec="minutes")
    # The model sometimes puts the words into the form.
    said_day = str(said_day or params.get("said_day") or "")
    try:
        if ONLY_A_TIME.fullmatch(proposals.plain_words(said_day)):
            right = next_such_time(given)
        else:
            right = move_to_said_day(given, said_day)
    except OverflowError:
        # A year like 9999. The check of the form refuses it.
        return params, ""
    return {**params, "at": right}, name_day(given, right)


def next_such_time(given):
    """"At 5 pm" is today while 5 pm is still to come, and else tomorrow. A later
    day stays: then the model knows it from what was said before."""
    now = store.now().replace(tzinfo=None)
    rings_at = dt.datetime.fromisoformat(given)
    tomorrow = now.date() + dt.timedelta(days=1)
    if rings_at.date() not in (now.date(), tomorrow):
        return given
    day = now.date() if rings_at.time() > now.time() else tomorrow
    return dt.datetime.combine(day, rings_at.time()).isoformat(timespec="minutes")


def due_on_said_day(due_date, said_day):
    """(the date of a to-do or None, what Kevin must hear about it)."""
    names_a_day = proposals.weekday_in(said_day) or proposals.says_today(said_day)
    if not due_date and not names_a_day:
        return None, ""
    # Only the words came: start at tomorrow, and move to the day they name.
    tomorrow = store.now().date() + dt.timedelta(days=1)
    right = move_to_said_day(due_date or tomorrow.isoformat(), said_day)
    return right, name_day(due_date, right)


def move_to_said_day(given, said_day):
    """"2027-01-06T15:00" and "next Tuesday" -> "2027-01-05T15:00"."""
    days = proposals.days_to_weekday(given, said_day)
    return proposals.move_by_days(given, days)


def name_day(given, right):
    """The weekday and the date for Kevin to say. Today needs no date."""
    correction = proposals.corrected(given, right)
    if correction:
        # Without this he sometimes sets a second one on the right day.
        correction += " It is already on the right day, so do not set it again."
    if right[:10] == store.now().date().isoformat():
        return correction
    return " That is %s.%s" % (proposals.weekday_and_date(right[:10]), correction)


def for_phone(owner, now):
    """This person's reminders from BEHIND ago to AHEAD, soonest first."""
    found = []
    for errand in store.of(owner, (store.LIVE, store.DONE)):
        if errand["kind"] != "remind":
            continue
        at = dt.datetime.fromisoformat(errand["params"]["at"])
        if now - BEHIND <= at <= now + AHEAD:
            found.append({"id": errand["id"], "at": errand["params"]["at"],
                          "text": errand["params"]["text"],
                          "source": errand["params"].get("source")})
    return sorted(found, key=_time_of)


def on_day(owner, day, time_zone):
    """This person's reminders of one day, soonest first. Kevin sets some for
    a day that is months away, which the phone's list does not have yet."""
    found = []
    for errand in store.of(owner, (store.LIVE, store.DONE)):
        if errand["kind"] != "remind":
            continue
        at = dt.datetime.fromisoformat(errand["params"]["at"])
        if at.astimezone(time_zone).date() == day:
            found.append({"at": errand["params"]["at"], "text": errand["params"]["text"]})
    return sorted(found, key=_time_of)


def for_service(method, path, person, body):
    """(status, answer) for Kevin's inbox, which sets reminders for a person
    from what he read. `person` is already proven."""
    if method == "GET" and path == "/api/service/quiet":
        start, end, _own = push.hours_for(person)
        return 200, {"from": start, "to": end}
    if method == "POST" and path == "/api/service/reminders":
        return _set_by_kevin(person, body)
    named = re.fullmatch(r"/api/service/reminders/(e[0-9a-f]{10})", path)
    if method == "DELETE" and named:
        if cancel(person, named.group(1), "the plan changed"):
            return 200, {"ok": True}
    return 404, {"error": "not found"}


def _set_by_kevin(person, form):
    """Set a reminder that nobody asked for. It keeps its source, so the app
    can say where it came from."""
    if not isinstance(form, dict):
        return 400, {"error": "send a JSON object"}
    source = form.get("source")
    if not isinstance(source, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", source):
        return 400, {"error": "'source' must be an app's short name, like email"}
    try:
        errand = spec.validate({"kind": "remind", "params": form}, store.now(),
                               MAX_DAYS_BY_KEVIN)
    except spec.Invalid as problem:
        return 400, {"error": str(problem)}
    if store.count_live(person, by_kevin=True) >= MAX_LIVE_BY_KEVIN:
        return 409, {"error": "this person has too many reminders"}
    errand["params"]["source"] = source
    errand_id = store.add(person, errand)
    store.log(person, "created", spec.describe(errand), errand_id)
    return 200, {"id": errand_id}


def cancel(person, errand_id, why):
    """Stop this person's reminder. False when they have no such one."""
    errand = store.get(errand_id)
    if errand is None or errand["owner"] != person:
        return False
    if errand["kind"] != "remind" or errand["state"] != store.LIVE:
        return False
    store.set_state(errand_id, store.CANCELLED)
    store.log(person, "cancelled", why, errand_id)
    return True


def _time_of(reminder):
    """When it rings, to sort by: the text can hold different time zones."""
    return dt.datetime.fromisoformat(reminder["at"])
