"""tasks.py -- the to-do lists of each person, in Kevin Tasks.

Off until TASKS_URL is set. Then Kevin's to-do tools use Kevin Tasks and no longer
Home Assistant. This service proves itself with the secret that Kevin's services
share, and names the person each time. A person who never opened Kevin Tasks has
no lists there.
"""
import datetime as dt
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

# Kevin Tasks' own service in the cluster.
TASKS_URL = os.environ.get("TASKS_URL", "").rstrip("/")
PATH = "/v1/service/tasks"
MAX_ANSWER_BYTES = 4 * 1024 * 1024
TIMEOUT_SECONDS = 20


class Unavailable(RuntimeError):
    """Kevin Tasks did not do it. The message can be shown to the person."""


class Missing(Unavailable):
    """The task is gone, or the person has no account there."""


def is_on():
    """Returns whether to-dos are in Kevin Tasks."""
    return bool(TASKS_URL and os.environ.get("MCP_TRUSTED_SECRET", ""))


def add(person, title, day=None, key=None, time=None, links=None, rule=None):
    """Makes a task on top of the person's default list. Returns its id. The same
    `key` again makes no second one. With a `time`, Kevin Tasks rings then. Each of
    the `links` has a url and a title. With a `rule` like FREQ=WEEKLY;BYDAY=FR it
    comes back after each time."""
    fields = {"title": title, "date": day}
    if time is not None:
        fields["time"] = time
    if links:
        fields["links"] = links
    if rule is not None:
        fields["rrule"] = rule
    task = _ask("POST", PATH, person, fields, key)
    return str(task["id"])


def add_once(person, fields, key):
    """Makes a task from `fields`. The same `key` again makes no second one."""
    _ask("POST", PATH, person, fields, key)


def list_open(person, day, last_day=None):
    """Returns the open tasks of one day, or of all days up to `last_day`."""
    return _list_between(person, day, last_day or day)


def list_with_time(person, first_day, last_day):
    """Returns the open tasks with a time on these days. Kevin Tasks rings for each.
    Somebody without an account there has none."""
    try:
        found = _list_between(person, first_day, last_day)
    except Missing:
        return []
    return [task for task in found if task["time"]]


def _list_between(person, first_day, last_day):
    """Returns the open tasks with a date from the first to the last day."""
    query = urllib.parse.urlencode({"from": first_day.isoformat(),
                                    "to": last_day.isoformat()})
    return _ask("GET", PATH + "?" + query, person)["tasks"]


def list_late(person):
    """Returns the open tasks with a date before today."""
    return _ask("GET", PATH + "?late=true", person)["tasks"]


def complete(person, task_id, day):
    """Finishes a task. `day` is the date it had when it was listed: a repeating
    task that has moved on since stays as it is. Returns whether it is finished."""
    path = "%s/%s/complete" % (PATH, _checked_id(task_id))
    changed = _ask("POST", path, person, {"date": day})["tasks"]
    return any(task["completed_at"] for task in changed)


def remove(person, task_id):
    """Deletes a task, unless the person did that already."""
    try:
        _ask("DELETE", "%s/%s" % (PATH, _checked_id(task_id)), person)
    except Missing:
        pass


def _checked_id(task_id):
    """The id comes from the model, so it must not change the path."""
    try:
        return str(uuid.UUID(task_id))
    except ValueError:
        raise Missing("There is no such to-do.") from None


def _ask(method, path, person, body=None, key=None):
    """Makes one call for a person and returns the answer. Without a `key`, a
    write gets a new one."""
    headers = {"X-MCP-Secret": os.environ.get("MCP_TRUSTED_SECRET", ""),
               "X-User-Email": person}
    content = None
    if method != "GET":
        headers["Idempotency-Key"] = key or str(uuid.uuid4())
    if body is not None:
        headers["Content-Type"] = "application/json"
        content = json.dumps(body).encode()
    request = urllib.request.Request(
        TASKS_URL + path, method=method, data=content, headers=headers)
    try:
        # The address is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read(MAX_ANSWER_BYTES))
    except urllib.error.HTTPError as error:
        if error.code == 404:
            raise Missing("It is not there, or this person has not opened "
                          "Kevin Tasks yet.") from None
        raise Unavailable("The to-do list refused it (%d)." % error.code) from None
    except (OSError, ValueError):
        raise Unavailable("The to-do list did not answer.") from None


def write_line(task):
    """One task in a few words, with what complete_task needs to find it."""
    words = "%s (list %s" % (_one_line(task["title"]), _one_line(task["list_title"]))
    words += ", %s" % task["date"]
    if task["time"]:
        words += " %s" % task["time"]
    if task["deadline"]:
        words += ", deadline %s" % task["deadline"]
    if task.get("rrule"):
        words += ", repeats"
    return "- %s) id: %s" % (words, listed_id(task))


def listed_id(task):
    """The id with the date, so that a repeating task is finished only once."""
    return "%s@%s" % (task["id"], task["date"])


def read_listed_id(text):
    """(task id, date) of a listed_id. The date is None when it is left out."""
    task_id, _, day = str(text).strip().partition("@")
    return task_id, day or None


def read_day(text):
    """The day of "2026-12-01", or None when it does not look like that."""
    try:
        return dt.datetime.strptime(text.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


def _one_line(words):
    """A person's words, short and on one line."""
    return " ".join(str(words).split())[:200]
