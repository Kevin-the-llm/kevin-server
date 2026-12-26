"""kevin.py -- Kevin's other services, as the reader needs them.

  the model     a helper of the chat server with no tools at all
  memory-mcp    the person's memories
  errand-runner the person's reminders and quiet hours
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import settings

MEMORY_URL = os.environ.get("MEMORY_URL", "").rstrip("/")
ERRANDS_URL = os.environ.get("ERRANDS_URL", "").rstrip("/")
READER_MODEL = os.environ.get("READER_AGENT_ID", "")
READER_KEY = os.environ.get("READER_API_KEY", "")
MODEL_PATHS = {"librechat": "/api/agents/v1/chat/completions",
               "openwebui": "/api/chat/completions"}


def is_configured():
    """True when the reader has a model and both services."""
    return all((settings.CHAT_URL, MEMORY_URL, ERRANDS_URL, READER_MODEL, READER_KEY))


def ask_model(system_text, user_text):
    """Kevin's answer. OSError or ValueError when he is busy or away."""
    body = {"model": READER_MODEL, "stream": False, "messages": [
        {"role": "system", "content": system_text},
        {"role": "user", "content": user_text}]}
    answer = _call("POST", settings.CHAT_URL + MODEL_PATHS[settings.CHAT_SERVER], body,
                   {"Authorization": "Bearer " + READER_KEY}, timeout=180)
    try:
        said = answer["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ValueError("the chat server sent no answer") from None
    if not isinstance(said, str):
        raise ValueError("the answer is not text")
    return said


def memories(owner):
    """What this person's memories say, without those that wait for a yes."""
    saved = []
    for memory in _call("GET", MEMORY_URL + "/memories", None, _as(owner)):
        if memory["state"] == "saved":
            saved.append(memory["content"])
    return saved


def add_memory(owner, content, source, written_by):
    """Keep a fact -> its name. Somebody else's words wait for a yes."""
    form = {"content": content, "source": source, "written_by": written_by}
    return _call("POST", MEMORY_URL + "/memories", form, _as(owner))["name"]


def drop_waiting_memory(owner, name):
    """Take back a memory that still waits. One the person kept stays."""
    path = "/memories/" + urllib.parse.quote(name, safe="")
    _call_or_gone("POST", MEMORY_URL + path, {"keep": False}, _as(owner))


def quiet_hours(owner):
    """(from hour, to hour) of this person."""
    hours = _call("GET", ERRANDS_URL + "/api/service/quiet", None, _as(owner))
    return hours["from"], hours["to"]


def add_reminder(owner, at, text, source):
    """Set a reminder -> its id, or None when the errand runner will not take
    it: the person has too many, or it is more than a year ahead."""
    form = {"at": at.isoformat(timespec="minutes"), "text": text, "source": source}
    try:
        return _call("POST", ERRANDS_URL + "/api/service/reminders", form, _as(owner))["id"]
    except urllib.error.HTTPError as problem:
        if problem.code in (400, 409):
            return None
        raise


def cancel_reminder(owner, reminder_id):
    """Take back a reminder that has not rung."""
    path = "/api/service/reminders/" + urllib.parse.quote(reminder_id, safe="")
    _call_or_gone("DELETE", ERRANDS_URL + path, None, _as(owner))


def _as(owner):
    """The headers that say for whom this service asks."""
    return {"X-MCP-Secret": settings.TRUSTED_SECRET, "X-User-Email": owner}


def _call_or_gone(method, url, body, headers):
    """Like _call, for something that may be gone already."""
    try:
        _call(method, url, body, headers)
    except urllib.error.HTTPError as problem:
        if problem.code != 404:
            raise


def _call(method, url, body, headers, timeout=20):
    """One JSON request -> the JSON answer."""
    raw = None
    if body is not None:
        raw = json.dumps(body).encode()
    request = urllib.request.Request(url, data=raw, method=method, headers={
        "Content-Type": "application/json", "User-Agent": settings.USER_AGENT, **headers})
    # The addresses are fixed config, not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)
