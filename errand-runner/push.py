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

import found_in
import people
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


def topic_of(owner, topics=None):
    """This owner's entry in the topics file. The file is keyed by email;
    one still keyed the old way (the part before the @) is read too, as long
    as no other owner shares that old key."""
    if topics is None:
        topics = _topics()
    if owner in topics:
        return topics[owner]
    old_key = people.old_owner_key(owner)
    if people.old_keys_to_move(people.OWNERS).get(old_key) == owner:
        return topics.get(old_key)
    return None


def login(owner):
    """(status, body): this person's OWN phone topic and its login, so the
    app on their phone can listen for their nudges. Only the signed-in
    person's topic is ever given out; there is no shared topic."""
    t = topic_of(owner)
    # The phone gets the login that can only READ this one topic. Never the
    # publisher login: that one can send to everybody's topic.
    reader = (t or {}).get("reader") or {}
    if not t or not reader.get("user"):
        return 404, {"error": "no phone topic for this person"}
    return 200, {"topic": urllib.parse.urlparse(t["url"]).path.strip("/"),
                 "user": reader["user"], "password": reader.get("password", "")}


def reminder_tag(errand_id):
    """The ntfy tag that names the reminder a push is about, or "". A phone
    that set its own alarm for that reminder skips the push."""
    errand = store.get(errand_id) if errand_id else None
    if errand is None or errand["kind"] != "remind":
        return ""
    return "reminder-" + errand["id"]


def with_source(text, errand_id):
    """(text, link) of a push. A reminder that Kevin set on his own says where
    he found it, because the person does not know it."""
    errand = store.get(errand_id) if errand_id else None
    if errand is None or errand["kind"] != "remind":
        return text, None
    origin = found_in.of_reminder(errand)
    words = found_in.words(origin["source"])
    if words:
        text += "\n%s." % words
    return text, origin["link"]


def send(target, title, text, tag="", link=None):
    req = urllib.request.Request(target["url"], data=text.encode(), method="POST")
    req.add_header("Title", title)
    if tag:
        req.add_header("Tags", tag)
    if link:
        req.add_header("Click", link)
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
        elif topic_of(owner, topics) is None:
            store.log(owner, "push-skipped", "no phone topic for this person",
                      row["errand"])
        else:
            try:
                text, link = with_source(row["detail"], row["errand"])
                sender(topic_of(owner, topics), "Kevin", text,
                       reminder_tag(row["errand"]), link)
                store.log(owner, "pushed", row["detail"], row["errand"])
                sent += 1
            except OSError as e:
                store.log(owner, "push-failed", str(e)[:120], row["errand"])
                continue                     # keep it for the next pass
        store.mark_pushed(row["n"])
    return sent
