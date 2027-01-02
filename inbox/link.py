"""link.py -- the address of the item that Kevin read, so that the person can open it.

The Kevin app opens these in Kevin Email, Kevin Calendar or Kevin Texts. Without the
app, a browser opens the website of Kevin Email or Kevin Calendar. Texts are only on
the phone, so they have no website.
"""
import datetime as dt
import json
import os
import re
import urllib.parse

import words

EMAIL_ID = re.compile(r"m_\w+", re.ASCII)
EVENT_ID = re.compile(r"[\w-]+", re.ASCII)
# Kevin Texts names an item <chat>.<newest text>.<its time>, with the phone's own numbers.
ITEM_ID = re.compile(r"(\d+)\.(.+)", re.ASCII)
TEXT_ID = re.compile(r"([sm]\d+)\.(\d+)", re.ASCII)


def to_item(item, about):
    """The address of a stored item, or None when its app has none. An item can hold
    many texts: then it is the address of the one that `about` came from."""
    source, source_id = item["source"], item["source_id"]
    if source == "email":
        return _to_email(source_id)
    if source == "calendar":
        return _to_event(source_id, item["starts_at"])
    if source == "text":
        return _to_text(item, about)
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


def _to_text(item, about):
    """An older Kevin Texts ignores what comes after the "?", and opens the chat."""
    match = ITEM_ID.fullmatch(item["source_id"])
    if match is None:
        return None
    chat, newest_text_id = match.groups()
    address = "kevintexts://thread/%s" % chat
    text = TEXT_ID.fullmatch(_text_about(item, about) or newest_text_id)
    if text is None:
        return address
    return "%s?text=%s&time=%s" % ((address,) + text.groups())


def _text_about(item, about):
    """The id of the first text that shares the most words with `about`, or None when
    none does. An older Kevin Texts does not say which texts are in an item."""
    text_ids = json.loads(item["text_ids"] or "[]")
    # The first line says who the chat is with.
    lines = item["text"].split("\n")[1:]
    if len(lines) != len(text_ids):
        return None
    best_id, most_shared = None, 0
    for text_id, line in zip(text_ids, lines):
        _writer, _colon, said = line.partition(": ")
        shared = len(words.words_of(about) & words.words_of(said))
        if shared > most_shared:
            best_id, most_shared = text_id, shared
    return best_id


def _website(setting):
    """The https address in a setting without its last slash, or None."""
    address = os.environ.get(setting, "").strip().rstrip("/")
    parts = urllib.parse.urlsplit(address)
    if parts.scheme != "https" or not parts.hostname:
        return None
    return address
