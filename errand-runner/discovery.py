"""discovery.py -- tells the apps where Kevin's other servers are.

The chat server's host answers GET /.well-known/kevin (the ingress sends
that one path here). The apps read it after a person types the chat
address, so they never have to guess a server's name from the chat's name:
a guess like errands.<parent domain> can belong to a stranger.

Each address comes from this pod's settings, set by whoever runs Kevin:

    KEVIN_ERRANDS_URL   this service's app API
    KEVIN_NTFY_URL      the push server
    KEVIN_MAIL_URL      Kevin Email's mail service
    KEVIN_CALENDAR_URL  Kevin Calendar's service
    KEVIN_TASKS_URL     Kevin Tasks' service
    KEVIN_MAPS_URL      Kevin Maps' service
    KEVIN_LINKS_URL     Kevin Texts' link previews
    KEVIN_SECURE_URL    Kevin Texts' secure chat relay

A server that is not set is left out, and the app turns that part off.
"""
import os
import urllib.parse

PATH = "/.well-known/kevin"
SETTINGS = {"errands": "KEVIN_ERRANDS_URL", "ntfy": "KEVIN_NTFY_URL",
            "mail": "KEVIN_MAIL_URL", "calendar": "KEVIN_CALENDAR_URL",
            "tasks": "KEVIN_TASKS_URL", "maps": "KEVIN_MAPS_URL",
            "links": "KEVIN_LINKS_URL", "secure": "KEVIN_SECURE_URL"}


def clean_address(address):
    """`address` as "https://host" or "https://host:port", or None when it is
    not a plain https address. The apps send logins there, so never http."""
    try:
        parts = urllib.parse.urlsplit((address or "").strip())
        port = parts.port
    except ValueError:
        return None
    if parts.scheme != "https" or not parts.hostname:
        return None
    if parts.username or parts.password or parts.query or parts.fragment:
        return None
    if parts.path not in ("", "/"):
        return None
    if port is None:
        return "https://" + parts.hostname.lower()
    return "https://%s:%d" % (parts.hostname.lower(), port)


def document(env=os.environ):
    """The JSON the apps read: {"version": 1, "errands": "https://...", ...}."""
    servers = {"version": 1}
    for name, setting in SETTINGS.items():
        address = clean_address(env.get(setting, ""))
        if address:
            servers[name] = address
    return servers
