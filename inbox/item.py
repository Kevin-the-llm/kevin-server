"""item.py -- the form of one item, the same for every app.

An app sends what is new, changed or deleted. The form never names the owner:
that comes from the login (server.py).
"""
import datetime as dt
import re

NEW, CHANGED, DELETED = "new", "changed", "deleted"
PERSON, OTHERS = "person", "others"
MAX_TEXT = 20000
MAX_ID = 200
MAX_TEXT_IDS = 1000
# A plain or a picture text, and its time in ms.
TEXT_ID = re.compile(r"[sm]\d{1,18}\.\d{1,15}", re.ASCII)
# A phone's clock can be a little ahead. More than this is a wrong time.
CLOCK_ERROR = dt.timedelta(days=1)


class Invalid(Exception):
    """The form is wrong. The message says what."""


def checked(form, sources, now):
    """The item in an app's form, with real times, or Invalid."""
    if not isinstance(form, dict):
        raise Invalid("send a JSON object")
    source = form.get("source")
    if not isinstance(source, str) or source not in sources:
        raise Invalid("'source' must be one of: %s" % ", ".join(sorted(sources)))
    change = form.get("change")
    if change not in (NEW, CHANGED, DELETED):
        raise Invalid("'change' must be new, changed or deleted")
    item = {"source": source, "source_id": _source_id(form.get("source_id")),
            "change": change, "written_by": OTHERS, "text": "",
            "sent_at": now, "starts_at": None, "ends_at": None, "text_ids": []}
    if change == DELETED:
        return item

    if form.get("written_by") not in (PERSON, OTHERS):
        raise Invalid("'written_by' must be person or others")
    item["written_by"] = form["written_by"]
    item["text"] = _text(form.get("text"))
    item["sent_at"] = _time(form.get("sent_at"), "sent_at")
    if item["sent_at"] > now + CLOCK_ERROR:
        raise Invalid("'sent_at' is in the future")
    if form.get("text_ids") is not None:
        item["text_ids"] = _text_ids(form["text_ids"])
    if form.get("starts_at") is not None:
        item["starts_at"] = _time(form["starts_at"], "starts_at")
        item["ends_at"] = item["starts_at"]
    if form.get("ends_at") is not None:
        if item["starts_at"] is None:
            raise Invalid("'ends_at' needs 'starts_at'")
        item["ends_at"] = _time(form["ends_at"], "ends_at")
        if item["ends_at"] < item["starts_at"]:
            raise Invalid("'ends_at' is before 'starts_at'")
    return item


def _source_id(value):
    """The app's own id for the item."""
    if not isinstance(value, str) or not re.fullmatch(r"[\x21-\x7e]{1,%d}" % MAX_ID, value):
        raise Invalid("'source_id' must be 1 to %d plain characters without spaces" % MAX_ID)
    return value


def _text_ids(value):
    """Kevin Texts' names of the texts in the item, one for each line after the first."""
    if not isinstance(value, list) or len(value) > MAX_TEXT_IDS:
        raise Invalid("'text_ids' must be a list of at most %d" % MAX_TEXT_IDS)
    for text_id in value:
        if not isinstance(text_id, str) or not TEXT_ID.fullmatch(text_id):
            raise Invalid("each of 'text_ids' must be like s12.1799510400000")
    return value


def _text(value):
    """The words, within the size limit."""
    if not isinstance(value, str) or not value.strip():
        raise Invalid("'text' is missing")
    if len(value) > MAX_TEXT:
        raise Invalid("'text' is over %d characters" % MAX_TEXT)
    return value


def _time(value, name):
    """A time with its zone. Without one, nobody knows which hour is meant."""
    if not isinstance(value, str):
        raise Invalid("'%s' is missing" % name)
    try:
        time = dt.datetime.fromisoformat(value)
        if time.tzinfo is None:
            raise Invalid("'%s' needs a time zone, like 2026-12-26T17:00-06:00" % name)
        return time.astimezone(dt.timezone.utc)
    except (ValueError, OverflowError):
        raise Invalid("'%s' is not a time" % name) from None
