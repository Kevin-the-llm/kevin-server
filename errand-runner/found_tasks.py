"""found_tasks.py -- the to-dos that Kevin found in what he reads on his own.

One in the person's own words goes to their list in Kevin Tasks at once, and Undo
in the Kevin app takes it back. One in somebody else's words waits here until the
person says yes in the app, so that no stranger can put things on their list.

A task from an email links back to it. Kevin Email knows by that link that the
email has a task already.
"""
import datetime as dt
import os
import re
import uuid

import discovery
import found_in
import proposals
import store
import tasks

PERSON, OTHERS = "person", "others"
MAX_TITLE = 100
MAX_WAITING = 20
EMAIL = "email"
# Two messages about one thing ask once, and a "no" counts for as long.
ALIKE_FOR = dt.timedelta(days=3)
WAITS_FOR = dt.timedelta(days=14)

SERVICE_PATH = "/api/service/tasks"
APP_PATH = "/api/found-tasks"
NOT_FOUND = 404, {"error": "not found"}


def for_service(method, path, person, form):
    """(status, answer) for Kevin's inbox. `person` is already proven."""
    if not tasks.is_on():
        return NOT_FOUND
    if method == "POST" and path == SERVICE_PATH:
        return _take(person, form)
    found_id = _id_in(path, SERVICE_PATH)
    if method == "DELETE" and found_id:
        if store.move_found_task(person, found_id, store.WAITING, store.CANCELLED):
            return 200, {"ok": True}
    return NOT_FOUND


def for_app(method, path, person, form=None):
    """(status, answer) for the Kevin app, with the person's own login."""
    if method == "GET" and path == APP_PATH:
        return 200, [_public(found) for found in _waiting(person)]
    found_id = _id_in(path, APP_PATH)
    if method != "POST" or not found_id:
        return NOT_FOUND
    if not isinstance(form, dict) or not isinstance(form.get("keep"), bool):
        return 400, {"error": 'send {"keep": true or false}'}
    for found in _waiting(person):
        if found["id"] == found_id:
            return _answer(person, found, form["keep"])
    return NOT_FOUND


def _id_in(path, door):
    """The id in <door>/<id>, or None for another path."""
    match = re.fullmatch(re.escape(door) + r"/([0-9a-f-]{36})", path)
    return match.group(1) if match else None


def _take(person, form):
    """Adds or keeps one to-do. The id is null when it is not wanted again."""
    problem = _problem_with(form)
    if problem:
        return 400, {"error": problem}
    title = proposals.clean_line(form["title"], MAX_TITLE)
    if _is_known(person, title):
        return 200, {"id": None}
    if form["written_by"] == OTHERS:
        return _ask_first(person, title, form)
    return _add_at_once(person, title, form)


def _ask_first(person, title, form):
    """Keeps a to-do until the person answers."""
    if len(_waiting(person)) >= MAX_WAITING:
        return 409, {"error": "too many to-dos wait for this person"}
    found = _new_found_task(title, form, store.WAITING)
    store.keep_found_task(person, found)
    return 200, {"id": found["id"]}


def _add_at_once(person, title, form):
    """Puts a to-do in the person's own words on their list."""
    found = _new_found_task(title, form, store.DONE)
    try:
        _add(person, found, _key_of_today(person, found))
    except tasks.Missing:
        return 200, {"id": None}
    except tasks.Unavailable as problem:
        return 502, {"error": str(problem)}
    store.keep_found_task(person, found)
    return 200, {"id": found["id"]}


def _new_found_task(title, form, state):
    """The to-do in the inbox's form, not stored yet."""
    return store.new_found_task(title, form.get("date"), form["source"], state,
                                form.get("source_id"), found_in.checked_link(form))


def _problem_with(form):
    """What is wrong with the inbox's form, or None."""
    if not isinstance(form, dict):
        return "send a JSON object"
    title = form.get("title")
    if not isinstance(title, str) or not proposals.clean_line(title, MAX_TITLE):
        return "'title' must be text"
    day = form.get("date")
    if day is not None and (not isinstance(day, str) or tasks.read_day(day) is None):
        return "'date' must look like 2026-12-01, or be null"
    source = form.get("source")
    if not isinstance(source, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", source):
        return "'source' must be an app's short name, like email"
    # An older inbox sends none.
    source_id = form.get("source_id")
    if source_id is not None and not isinstance(source_id, str):
        return "'source_id' must be the app's own id, as text"
    if form.get("written_by") not in (PERSON, OTHERS):
        return "'written_by' must be person or others"
    return None


def _key_of_today(person, found):
    """The same key for the same to-do all day. When an answer gets lost, the inbox
    sends the to-do again as a new one, and that must not make a second task."""
    today = store.now().date().isoformat()
    parts = (today, person, found["source"], found["title"], found["day"] or "")
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "\n".join(parts)))


def _add(person, found, key):
    """Puts it on the person's list. The same key again makes no second task."""
    task_id = tasks.add(person, found["title"], found["day"], key, links=_links_of(found))
    # The app's Undo reads the task's id in this row.
    store.log(person, "todo-added", found["title"], task_id)


def _links_of(found):
    """The link to the email that a to-do is from, as Kevin Email makes it
    (link_to in its kevin_tasks.py). Other apps have no links yet."""
    source_id = found["source_id"]
    website = discovery.clean_address(os.environ.get("KEVIN_MAIL_URL", ""))
    if found["source"] != EMAIL or website is None:
        return []
    if not source_id or not re.fullmatch(r"m_\w+", source_id, re.ASCII):
        return []
    return [{"url": "%s/#/email/%s" % (website, source_id), "title": "The email it came from"}]


def _answer(person, found, keep):
    """The person's yes or no."""
    if not keep:
        store.move_found_task(person, found["id"], store.WAITING, store.REFUSED)
        return 200, {"ok": True}
    # Before the call, so that only one of two phones adds it.
    if not store.move_found_task(person, found["id"], store.WAITING, store.DONE):
        return NOT_FOUND
    try:
        _add(person, found, found["id"])
    except tasks.Unavailable as problem:
        store.move_found_task(person, found["id"], store.DONE, store.WAITING)
        if isinstance(problem, tasks.Missing):
            return 409, {"error": "Open Kevin Tasks once, then say yes again."}
        return 502, {"error": str(problem)}
    return 200, {"ok": True}


def _waiting(person):
    """What still waits for this person's answer, oldest first."""
    return store.found_tasks(person, store.now() - WAITS_FOR, (store.WAITING,))


def _is_known(person, title):
    """True when the person has this to-do already, or said no to it. "Add milk to
    my list" is done in the chat, and the same message comes here a moment later."""
    since = store.now() - ALIKE_FOR
    titles = store.details_since(person, "todo-added", since)
    states = (store.WAITING, store.DONE, store.REFUSED)
    for found in store.found_tasks(person, since, states):
        titles.append(found["title"])
    for known_title in titles:
        if _words_of(known_title) == _words_of(title):
            return True
    return False


def _words_of(title):
    """The words without their order, case and punctuation."""
    return set(re.findall(r"\w+", title.lower()))


def _public(found):
    """What the app gets."""
    return {"id": found["id"], "title": found["title"], "date": found["day"],
            "source": found["source"], "link": found["link"]}
