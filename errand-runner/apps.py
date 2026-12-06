"""apps -- Kevin finds an Android app and the app shows it as a card.

Like maps.py: the server finds the facts and writes them in a fixed form. The
first line of the answer is the form, as JSON; the Kevin app reads only that
line (from the tool's own output, never from the model's words) and draws a
card that opens the store. So the model can never make up a store link.

Two stores, in this order:
  fdroid  your own F-Droid store, when OWN_STORE_INDEX is set. A build there
          is shown first: the same id as on Play, "<play id>.<anything>", or
          the same name.
  play    the best match on Google Play, with its icon and maker.

Store text is written by app makers, and the model reads this answer (the
same model has the house tools). So the answer carries as little of it as
it can: no Play summary at all, and a name and maker cut to plain letters,
digits and a few marks, 60 at most. Each one also goes through
injection_rules.py ("a filter, not a fence"): a flagged maker is left out,
and an app with a flagged name is not shown. Your own store's text gets the
same check.

Google Play is reached only by find_app, with play.google.com approved for
that one call (PLAY_HOSTS). It is not on the guard's built-in list, so no
other errand may read Play pages without a person saying yes.

The two fetchers are passed in, so the tests need no network.
"""
import html
import json
import os
import re
import time
import urllib.parse

import injection_rules

MAX_NAME = 120
MAX_TEXT = 200
PLAY = "https://play.google.com"
ICON_HOST = "play-lh.googleusercontent.com"
# The index-v2.json of your own F-Droid store. Empty = no own store.
OWN_STORE_INDEX = os.environ.get("OWN_STORE_INDEX", "")
OWN_STORE_TTL = 600
OWN_STORE_RETRY = 60       # a failed read is tried again after this long
PLAY_HOSTS = frozenset({"play.google.com"})
MAX_LABEL = 60

# An Android package name: two or more dotted parts, each starting with a letter.
APP_ID = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$")
_DETAILS = re.compile(r'/store/apps/details\?id=([A-Za-z0-9._]+)')
_META = re.compile(r'<meta\b[^>]*>', re.I)
_DEV = re.compile(r'href="/store/apps/dev(?:eloper)?\?id=[^"]*"[^>]*>\s*<span>([^<]{1,100})</span>')

_own_store_cache = {"at": 0.0, "apps": None}


def clean(text, limit=MAX_TEXT):
    """One line of plain text: no control letters, no extra spaces."""
    t = re.sub(r"[\x00-\x1f\x7f]+", " ", html.unescape(str(text or "")))
    return " ".join(t.split())[:limit]


def label(text):
    """A store name or maker as plain words: letters, digits, spaces and
    + & : . , ' ! ( ) -, at most MAX_LABEL. Anything else becomes a space."""
    t = re.sub(r"[^A-Za-z0-9 +&:.,'!()\-]", " ", clean(text))
    return " ".join(t.split())[:MAX_LABEL].strip()


def safe(text):
    """True when the text has nothing that reads like an order to the model."""
    return injection_rules.scan(text)[0] == 0


def _words(name):
    """'Netflix app' -> 'netflix'; 'Signal for Android' -> 'signal'."""
    w = re.sub(r"[^a-z0-9 ]", " ", name.lower()).split()
    drop = {"android", "app", "apps", "the", "for", "play", "store"}
    return " ".join(x for x in w if x not in drop)


def _meta(page):
    """og:* tags of a page, as {"title": ..., "image": ..., "description": ...}."""
    out = {}
    for tag in _META.findall(page):
        prop = re.search(r'property="og:([a-z]+)"', tag)
        val = re.search(r'content="([^"]*)"', tag)
        if prop and val and prop.group(1) not in out:
            out[prop.group(1)] = val.group(1)
    return out


def play_card(name, fetch):
    """The best Google Play match for `name`, as a card dict, or None."""
    q = urllib.parse.quote(name)
    page = fetch("%s/store/search?q=%s&c=apps&hl=en&gl=US" % (PLAY, q))
    found = next((m for m in _DETAILS.findall(page) if APP_ID.match(m)), None)
    if not found:
        return None
    page = fetch("%s/store/apps/details?id=%s&hl=en&gl=US" % (PLAY, found))
    meta = _meta(page)
    title = clean(meta.get("title", ""))
    if title.endswith(" - Apps on Google Play"):
        title = title[:-len(" - Apps on Google Play")]
    title = label(title)
    if not title or not safe(title):
        return None
    card = {"store": "play", "id": found, "name": title}
    dev = _DEV.search(page)
    by = label(dev.group(1)) if dev else ""
    if by and safe(by):
        card["by"] = by
    icon = html.unescape(meta.get("image", ""))
    u = urllib.parse.urlsplit(icon)
    if u.scheme == "https" and u.hostname == ICON_HOST and len(icon) <= 400:
        card["icon"] = icon
    return card


def own_store_apps(fetch, now=None):
    """{package id: (name, summary)} from your own store, cached 10 min."""
    if not OWN_STORE_INDEX:
        return {}
    now = time.time() if now is None else now
    cache = _own_store_cache
    if cache["apps"] is None or now - cache["at"] > OWN_STORE_TTL:
        try:
            index = json.loads(fetch(OWN_STORE_INDEX))
        except Exception:  # noqa: BLE001 -- keep the last good list, try again soon
            if cache["apps"] is None:
                raise
            cache["at"] = now - OWN_STORE_TTL + OWN_STORE_RETRY
            return cache["apps"]
        apps = {}
        for pid, p in (index.get("packages") or {}).items():
            m = p.get("metadata") or {}
            name = label((m.get("name") or {}).get("en-US", ""))
            summary = clean((m.get("summary") or {}).get("en-US", ""))
            if APP_ID.match(pid) and name and safe(name):
                apps[pid] = (name, summary if safe(summary) else "")
        cache.update(at=now, apps=apps)
    return cache["apps"]


def _matches_play_id(package_id, play_id):
    """True for the Play app's own id or a build of it, like '<play id>.custom'."""
    if not play_id:
        return False
    return package_id == play_id or package_id.startswith(play_id + ".")


def own_store_card(name, play_id, apps):
    """Your own store's build that matches the Play app or the asked name."""
    wanted_words = _words(name)
    found_id = None
    for package_id in sorted(apps):
        if _matches_play_id(package_id, play_id):
            found_id = package_id
            break
    if found_id is None and wanted_words:
        for package_id, (app_name, _summary) in sorted(apps.items()):
            if _words(app_name) == wanted_words:
                found_id = package_id
                break
    if found_id is None:
        return None
    app_name, summary = apps[found_id]
    return {"store": "fdroid", "id": found_id, "name": app_name, "summary": summary}


def find(name, play_fetch, own_store_fetch):
    """The answer for "find the <name> app", or a refusal that starts with
    "Not"."""
    want = clean(name, MAX_NAME)
    if len(want) < 2:
        return "Not found. Say the app's name."
    play = own = None
    try:
        play = play_card(want, play_fetch)
    except Exception:  # noqa: BLE001 -- the store did not answer; try your own store
        play = None
    try:
        own = own_store_card(want, play and play["id"], own_store_apps(own_store_fetch))
    except Exception:  # noqa: BLE001 -- your own store did not answer
        own = None
    cards = [c for c in (own, play) if c]
    if not cards:
        return "Not found: no app called %s in your own store or on Google Play." % want
    form = json.dumps({"device": "apps", "cards": cards})
    words = []
    if own:
        words.append("Your own store has %s." % own["name"])
    if play:
        words.append("Google Play has %s%s." % (
            play["name"], " by " + play["by"] if play.get("by") else ""))
    return form + "\n" + " ".join(words) + (
        " The chat shows a card to open it. Do not write a link.")
