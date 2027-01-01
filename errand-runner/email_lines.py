"""email_lines.py -- the email lines of the morning summary.

Kevin Email says how many emails need the person, and gives a name and a few
words for the first ones. Its Kevin wrote those words about a stranger's mail, so
they are only shown: no model reads them here.
"""
import json
import os
import urllib.request

# Kevin Email's own service in the cluster. Unset: no email in the summary.
MAIL_URL = os.environ.get("MAIL_URL", "").rstrip("/")
PATH = "/v1/service/needs-you"
MAX_ANSWER_BYTES = 64 * 1024
TIMEOUT_SECONDS = 20
MOST_EMAILS = 3
MOST_LETTERS = 120


def read(person):
    """The lines about this person's email, or none when nothing needs them.
    Raises OSError or ValueError when Kevin Email is away."""
    secret = os.environ.get("MCP_TRUSTED_SECRET", "")
    if not MAIL_URL or not secret:
        return []
    return write(_ask(person, secret))


def write(answer):
    """The lines for one answer: how many emails need the person, then who wrote."""
    count = answer["count"]
    if not isinstance(count, int):
        raise ValueError("the count is not a number")
    if count < 1:
        return []
    lines = ["1 email needs you" if count == 1 else "%d emails need you" % count]
    for email in answer["threads"][:MOST_EMAILS]:
        words = "%s: %s" % (email["from"], email["what"])
        lines.append(" ".join(words.split())[:MOST_LETTERS])
    return lines


def _ask(person, secret):
    """Kevin Email's answer for one person."""
    request = urllib.request.Request(
        MAIL_URL + PATH, headers={"X-MCP-Secret": secret, "X-User-Email": person})
    # The address is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return json.loads(response.read(MAX_ANSWER_BYTES))
