"""link.py -- the address of the item that Kevin read, so that the person can open it.

The Kevin app opens these in Kevin Email, Kevin Calendar or Kevin Texts. Without the
app, a browser opens the website of Kevin Email or Kevin Calendar. Texts are only on
the phone, so they have no website.
"""
import datetime as dt
import os
import re
import urllib.parse

EMAIL_ID = re.compile(r"m_\w+", re.ASCII)
EVENT_ID = re.compile(r"[\w-]+", re.ASCII)
# Kevin Texts names an item <chat>.<text>.<time>, with the phone's number for the chat.
TEXT_ID = re.compile(r"(\d+)\..+", re.ASCII)


def to_item(item):
    """The address of a stored item, or None when its app has none."""
    source, source_id = item["source"], item["source_id"]
    if source == "email":
        return _to_email(source_id)
    if source == "calendar":
        return _to_event(source_id, item["starts_at"])
    if source == "text":
        return _to_chat(source_id)
    return None


def _to_email(message_id):
    """Kevin Email writes the same address in its tasks."""
    website = _website("KEVIN_MAIL_URL")
    if website is None or not EMAIL_ID.fullmatch(message_id):
        return None
    return "%s/#/email/%s" % (website, message_id)


def _to_event(event_id, starts_at):
    """The time is in it, because a series has one id for all its events."""
    website = _website("KEVIN_CALENDAR_URL")
    if website is None or starts_at is None or not EVENT_ID.fullmatch(event_id):
        return None
    milliseconds = int(dt.datetime.fromisoformat(starts_at).timestamp() * 1000)
    return "%s/#/event/%s/%d" % (website, event_id, milliseconds)


def _to_chat(source_id):
    """Kevin Texts opens the chat, not the one text in it."""
    match = TEXT_ID.fullmatch(source_id)
    if match is None:
        return None
    return "kevintexts://thread/%s" % match.group(1)


def _website(setting):
    """The https address in a setting without its last slash, or None."""
    address = os.environ.get(setting, "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != "https" or not parts.hostname:
        return None
    return address
