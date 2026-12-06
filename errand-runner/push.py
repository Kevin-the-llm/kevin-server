"""push.py -- send what an errand found to its owner's phone.

One private ntfy topic per person, each with its own login, read from a JSON
file that is a mounted Secret (never in git):

    {"alex": {"url": "http://ntfy.../alex-topic", "user": "...", "password": "..."}}

So one adult never receives the other's news: there is no shared topic.

PUSH_DRY_RUN=1 (the default) sends nothing: the item is marked "would-push" in
the activity log, which the app shows. That is the dry-run week -- a person
reads what WOULD have been sent before the phone starts to buzz.

Quiet hours: nothing is sent between QUIET_FROM and QUIET_TO (22:00-07:00 by
default). It waits in the log and goes out in the morning. A person can set
their own hours in the app (store.quiet_hours); then theirs count for them.
"""
import base64
import json
import os
import urllib.parse
import urllib.request

import store

TOPICS = os.environ.get("PUSH_TOPICS_FILE", "/secrets/push.json")
DRY = os.environ.get("PUSH_DRY_RUN", "1") != "0"
QUIET_FROM = int(os.environ.get("QUIET_FROM", "22"))
QUIET_TO = int(os.environ.get("QUIET_TO", "7"))


def quiet(hour):
    """True in the household's quiet hours."""
    return in_window(hour, QUIET_FROM, QUIET_TO)


def in_window(hour, start, end):
    """True when `hour` is from `start` up to (not with) `end`. A window
    can run past midnight (22 to 7). The same start and end: no window."""
    if start == end:
        return False
    if start > end:
        return hour >= start or hour < end
    return start <= hour < end


def hours_for(owner):
    """(from, to, own): this person's quiet hours, and if they chose them."""
    own = store.quiet_hours(owner)
    if own:
        return own[0], own[1], True
    return QUIET_FROM, QUIET_TO, False


def quiet_for(owner, hour):
    """True in this person's quiet hours."""
    start, end, _ = hours_for(owner)
    return in_window(hour, start, end)


def _topics():
    try:
        with open(TOPICS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def login(owner):
    """(status, body): this person's OWN phone topic and its login, so the
    app on their phone can listen for their nudges. Only the signed-in
    person's topic is ever given out; there is no shared topic."""
    t = _topics().get(owner)
    # The phone gets the login that can only READ this one topic. Never the
    # publisher login: that one can send to everybody's topic.
    reader = (t or {}).get("reader") or {}
    if not t or not reader.get("user"):
        return 404, {"error": "no phone topic for this person"}
    return 200, {"topic": urllib.parse.urlparse(t["url"]).path.strip("/"),
                 "user": reader["user"], "password": reader.get("password", "")}


def send(target, title, text):
    req = urllib.request.Request(target["url"], data=text.encode(), method="POST")
    req.add_header("Title", title)
    if target.get("user"):
        cred = "%s:%s" % (target["user"], target.get("password", ""))
        req.add_header("Authorization",
                       "Basic " + base64.b64encode(cred.encode()).decode())
    # The URL is this person's ntfy topic from the operator's topics file, not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(req, timeout=15) as r:
        r.read()


def deliver(sender=send):
    """Push every finding not pushed yet, except to a person in their quiet
    hours: theirs wait, unpushed, for the next pass. Returns how many went out."""
    hour = store.now().hour
    topics, sent = _topics(), 0
    for row in store.unpushed(("fired", "nudge")):
        owner = row["owner"]
        if quiet_for(owner, hour):
            continue
        if DRY:
            store.log(owner, "would-push", row["detail"], row["errand"])
        elif owner not in topics:
            store.log(owner, "push-skipped", "no phone topic for this person",
                      row["errand"])
        else:
            try:
                sender(topics[owner], "Kevin", row["detail"])
                store.log(owner, "pushed", row["detail"], row["errand"])
                sent += 1
            except OSError as e:
                store.log(owner, "push-failed", str(e)[:120], row["errand"])
                continue                     # keep it for the next pass
        store.mark_pushed(row["n"])
    return sent
