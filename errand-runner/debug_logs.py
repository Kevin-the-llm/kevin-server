"""debug_logs.py -- keeps the debug logs that people send from their apps.

A person reads the log in the app and taps Send. It lands here as one text
file, for whoever runs Kevin to read. No model reads it, and no app can get it
back out: the files are only in this service's own storage.
"""
import os
import secrets

import store

FOLDER = os.path.join(os.path.dirname(store.DB), "debug-logs")
# The newest ones stay, so the logs can never fill the disk.
MOST_KEPT = 50
MAX_BODY = 256 * 1024
MAX_APP_NAME = 40


class Invalid(ValueError):
    """The form is not a debug log."""


def _printable(text):
    """`text` without control characters, which could change a terminal that
    shows the file. Line breaks stay."""
    kept = []
    for character in text:
        if character == "\n" or character.isprintable():
            kept.append(character)
    return "".join(kept)


def read_form(form):
    """The app's name and the log from {"app": "...", "log": "..."}."""
    if not isinstance(form, dict):
        raise Invalid("send {\"app\": \"...\", \"log\": \"...\"}")
    app, log = form.get("app"), form.get("log")
    if not isinstance(app, str) or not isinstance(log, str):
        raise Invalid("'app' and 'log' must be text")
    app = " ".join(_printable(app).split())[:MAX_APP_NAME]
    log = _printable(log).strip()
    if not app or not log:
        raise Invalid("'app' and 'log' must not be empty")
    return app, log


def keep(account, form):
    """Saves one log and returns its file name."""
    app, log = read_form(form)
    now = store.now()
    name = "%s-%s.txt" % (now.strftime("%Y%m%d-%H%M%S"), secrets.token_hex(3))
    os.makedirs(FOLDER, mode=0o700, exist_ok=True)
    with open(os.path.join(FOLDER, name), "w", encoding="utf-8") as file:
        file.write("From: %s\nApp: %s\nReceived: %s\n\n%s\n"
                   % (account, app, store.iso(now), log))
    _remove_old()
    return name


def _remove_old():
    """Deletes all but the newest logs. The names start with the time."""
    names = sorted(os.listdir(FOLDER))
    for name in names[:-MOST_KEPT]:
        try:
            os.remove(os.path.join(FOLDER, name))
        except FileNotFoundError:
            pass  # A log that came at the same time removed it first.
