"""found_in.py -- where Kevin found what he says on his own.

The inbox sends a source, like "email", and a link to the item with each reminder
and to-do. The person must be able to see it, and the chat must not guess it.
"""
import re

NAMES = {"chat": "a chat", "text": "a text message", "email": "an email",
         "calendar": "the calendar"}
MAX_LINK = 500
# A website of this house, or a chat in Kevin Texts.
A_LINK = re.compile(r"(https://|kevintexts://thread/)[\x21-\x7e]+")


def words(source):
    """Like "From an email", or "" for no source or one without a name here."""
    name = NAMES.get(source)
    return "From " + name if name else ""


def checked_link(form):
    """The link in the inbox's form, or None. An older inbox sends none."""
    link = form.get("link")
    if not isinstance(link, str) or len(link) > MAX_LINK:
        return None
    return link if A_LINK.fullmatch(link) else None


def of_reminder(errand):
    """The source and the link of a reminder, for the app. Both are None for one
    that the person asked for."""
    params = errand["params"]
    return {"source": params.get("source"), "link": params.get("link")}
