"""kevin.py -- Kevin's other services, as the reader needs them.

  the model     the chat model, asked straight from Ollama, so without any tools
  memory-mcp    the person's memories
  errand-runner the person's reminders and quiet hours
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

import link
import settings

MEMORY_URL = os.environ.get("MEMORY_URL", "").rstrip("/")
ERRANDS_URL = os.environ.get("ERRANDS_URL", "").rstrip("/")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "").rstrip("/")
# It must be the chat's own model: another one could push that one off the
# graphics card.
READER_MODEL = os.environ.get("READER_MODEL", "")
MAX_ANSWER_TOKENS = 800


def is_configured():
    """True when the reader has a model and both services."""
    return all((OLLAMA_URL, READER_MODEL, MEMORY_URL, ERRANDS_URL))


def ask_model(system_text, user_text):
    """Kevin's answer. OSError or ValueError when he is busy or away."""
    body = {
        "model": READER_MODEL,
        "stream": False,
        # Thinking takes minutes, and live chats would wait for it.
        "think": False,
        "format": "json",
        "messages": [{"role": "system", "content": system_text},
                     {"role": "user", "content": user_text}],
        # No num_ctx here: another context size would load the model again.
        "options": {"temperature": 0, "num_predict": MAX_ANSWER_TOKENS},
    }
    answer = _call("POST", OLLAMA_URL + "/api/chat", body, {}, timeout=180)
    try:
        said = answer["message"]["content"]
    except (KeyError, TypeError):
        raise ValueError("Ollama sent no answer") from None
    if not isinstance(said, str):
        raise ValueError("the answer is not text")
    return said


def memories(owner):
    """What this person's memories say, without those that wait for a yes."""
    return [memory["content"] for memory in _memories_in_state(owner, "saved")]


def waiting_memories(owner):
    """The memories that wait for this person's yes, with "name" and "content"."""
    return _memories_in_state(owner, "waiting")


def _memories_in_state(owner, state):
    """This person's memories in one state."""
    return [memory for memory in all_memories(owner) if memory["state"] == state]


def all_memories(owner):
    """This person's memories for the Kevin app, with those that wait."""
    return _call("GET", MEMORY_URL + "/memories", None, _as(owner))


def answer_memory(owner, name, keep):
    """The person's yes or no to a memory that waits."""
    return _call("POST", _memory_address(name), {"keep": keep}, _as(owner))


def write_memory(owner, content):
    """Keep what the person typed as a new memory."""
    form = {"content": content, "source": "chat", "written_by": "person"}
    return _call("POST", MEMORY_URL + "/memories", form, _as(owner))


def change_memory(owner, name, content):
    """Put the person's own words in a memory."""
    return _call("PUT", _memory_address(name), {"content": content}, _as(owner))


def delete_memory(owner, name):
    """Remove a memory for good."""
    return _call("DELETE", _memory_address(name), None, _as(owner))


def _memory_address(name):
    """The door of one memory. The name can come from a phone, so it is quoted
    to stay one part of the path."""
    return MEMORY_URL + "/memories/" + urllib.parse.quote(name, safe="")


def add_memory(owner, content, source, written_by):
    """Ask the person about a fact Kevin found -> its name. It waits for a yes."""
    form = {"content": content, "source": source, "written_by": written_by,
            "waits": True}
    return _call("POST", MEMORY_URL + "/memories", form, _as(owner))["name"]


def drop_waiting_memory(owner, name):
    """Take back a memory that still waits -> True. False when the person said
    yes or no to it: then it stays as it is."""
    try:
        _call("POST", _memory_address(name), {"keep": False}, _as(owner))
    except urllib.error.HTTPError as problem:
        if problem.code != 404:
            raise
        return False
    return True


def quiet_hours(owner):
    """(from hour, to hour) of this person."""
    hours = _call("GET", ERRANDS_URL + "/api/service/quiet", None, _as(owner))
    return hours["from"], hours["to"]


def add_reminder(owner, at, text, item):
    """Set a reminder -> its id, or None when the errand runner will not take
    it: the person has too many, or it is more than a year ahead."""
    form = {"at": at.isoformat(timespec="minutes"), "text": text,
            "source": item["source"], "link": link.to_item(item)}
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


def add_task(owner, title, day, item):
    """Hand over a to-do Kevin found in an item -> its id, or None when the person
    has it already, said no to it, has no Kevin Tasks, or has too many that wait."""
    form = {"title": title, "date": day, "source": item["source"],
            "source_id": item["source_id"], "written_by": item["written_by"],
            "link": link.to_item(item)}
    try:
        return _call("POST", ERRANDS_URL + "/api/service/tasks", form, _as(owner))["id"]
    except urllib.error.HTTPError as problem:
        if problem.code in (400, 404, 409):
            return None
        raise


def drop_waiting_task(owner, task_id):
    """Take back a to-do -> True. False when it is on the person's list already
    or they said no: then it stays as it is."""
    path = "/api/service/tasks/" + urllib.parse.quote(task_id, safe="")
    try:
        _call("DELETE", ERRANDS_URL + path, None, _as(owner))
    except urllib.error.HTTPError as problem:
        if problem.code != 404:
            raise
        return False
    return True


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
