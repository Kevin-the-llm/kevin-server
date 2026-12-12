"""Add-ons: your own Python modules on top of this image.

Some households have features that only make sense at home. Instead of
changing this code, build an image FROM this one, copy your modules next to
server.py, and name them in ERRAND_ADDONS, comma-separated. Each module may
define any of these functions. All of them are optional.

  setup(mcp)                  add tools or routes on the tool port
  api_get(api, path)          answer a GET on the app port. True if it did.
  api_post(api, path, size)   answer a POST on the app port. True if it did.
  heard(account, audio)       a dict of more fields for a speech-to-text answer
  nudge_candidates(now, ask)  more nudge candidates for the household. One
                              with a "for" set goes only to those owners.

The app doors of add-ons are asked first, so an add-on may also answer a
built-in door its own way. `api` is the request handler: api._account() and api._who() check the login
the same way the built-in doors do, and api._send(code, body) answers.
An add-on that fails to load stops the start, so a typo is never silent.
"""
import importlib
import os

LOADED = []


def names():
    """The module names in ERRAND_ADDONS, in order."""
    wanted = []
    for name in os.environ.get("ERRAND_ADDONS", "").split(","):
        name = name.strip()
        if name:
            wanted.append(name)
    return wanted


def load():
    """Import every add-on once. Returns the loaded modules."""
    if not LOADED:
        for name in names():
            LOADED.append(importlib.import_module(name))
    return LOADED


def setup(mcp):
    """Let each add-on add its tools and routes."""
    for addon in LOADED:
        if hasattr(addon, "setup"):
            addon.setup(mcp)


def api_get(api, path):
    """True when an add-on answered this GET."""
    for addon in LOADED:
        if hasattr(addon, "api_get") and addon.api_get(api, path):
            return True
    return False


def api_post(api, path, size):
    """True when an add-on answered this POST."""
    for addon in LOADED:
        if hasattr(addon, "api_post") and addon.api_post(api, path, size):
            return True
    return False


def heard(account, audio):
    """The extra fields every add-on gives for one heard sentence."""
    extra = {}
    for addon in LOADED:
        if hasattr(addon, "heard"):
            extra.update(addon.heard(account, audio) or {})
    return extra


def nudge_candidates(now, ask):
    """The add-ons' nudge candidates. One add-on that fails adds nothing."""
    found = []
    for addon in LOADED:
        if not hasattr(addon, "nudge_candidates"):
            continue
        try:
            found.extend(addon.nudge_candidates(now, ask))
        except Exception:  # noqa: BLE001 -- a source that is down adds nothing
            continue
    return found
