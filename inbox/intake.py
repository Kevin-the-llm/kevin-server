"""intake.py -- what happens to one item that an app sends.

Each answer is one word, so that the app knows not to send the item again.
"""
import datetime as dt
import hashlib
import hmac
import json

import guard
import item as items
import store

KEPT = "kept"              # Kevin will read it
UNCHANGED = "unchanged"    # it came before, exactly like this
OFF = "off"                # the person turned Kevin's memory off for this app
OLD = "old"                # from before the switch was on, or a past event
HELD = "held"              # the guard stopped it
UNKNOWN = "unknown"        # deleted, but it never came here

# The very first item of an app is a few moments older than its switch.
FIRST_ITEM_AGE = dt.timedelta(minutes=10)


def take(owner, item, now, digest_key):
    """Check one item and store it for Kevin. Returns one of the words above."""
    is_on, started_at = store.switch(owner, item["source"], now - FIRST_ITEM_AGE)
    if not is_on:
        return OFF
    known = store.known_digest(owner, item["source"], item["source_id"])
    if item["change"] == items.DELETED and known is None:
        return UNKNOWN
    digest = _digest(item, digest_key)
    if digest == known:
        return UNCHANGED
    if item["change"] == items.DELETED:
        return _keep(owner, item, digest, now)
    # A known item that moved into the past still has a reminder to take back.
    if known is None and _is_old(item, started_at, now):
        return OLD

    item = dict(item, text=guard.clean(item["text"]))
    reason = guard.problem_with(item["text"])
    if reason:
        store.log_held(owner, item["source"], reason, now)
        store.keep(owner, dict(item, text=""), digest, now, state=store.HELD)
        return HELD
    return _keep(owner, item, digest, now)


def _keep(owner, item, digest, now):
    """Store the item for Kevin, unless the switch went off meanwhile."""
    if store.keep(owner, item, digest, now):
        return KEPT
    return OFF


def _is_old(item, started_at, now):
    """True for what Kevin must not go back to. An event counts by its own
    time: one still to come is read, also when it was planned long ago."""
    if item["starts_at"] is not None:
        return item["ends_at"] < now
    return item["sent_at"] < started_at


def _digest(item, digest_key):
    """A mark that tells if an item changed, once its words are gone. It is
    keyed, so a short text cannot be guessed back from it."""
    parts = [item["text"], item["written_by"], str(item["starts_at"]), str(item["ends_at"])]
    if item["change"] == items.DELETED:
        parts = [items.DELETED]
    message = json.dumps(parts).encode()
    return hmac.new(digest_key.encode(), message, hashlib.sha256).hexdigest()
