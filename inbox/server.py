"""inbox -- the one door for everything Kevin reads on his own.

Texts, email, events and chats all come here, through the same call. A new app
joins by making that call, and nothing in Kevin has to change for it.

  POST /api/items      one new, changed or deleted item (item.py)
  GET  /api/switches   is Kevin's memory on, for each app
  POST /api/switches   {"source": "email", "on": true}
  GET  /api/held       what the guard held back, without its words

  POST /api/not-useful/<reminder id>  take one of Kevin's own reminders back,
                       and make no more like it

The Kevin app also shows the person's memories, which memory-mcp keeps:

  GET    /api/memories         all of them, with those that wait for a yes
  POST   /api/memories         {"content": "..."} a new one, in their own words
  POST   /api/memories/<name>  {"keep": true or false} for one that waits
  PUT    /api/memories/<name>  {"content": "..."} other words for one
  DELETE /api/memories/<name>  forget one

WHOSE ITEM IS THIS? A phone sends the person's chat login, and the chat server
says whose it is. Kevin's other services send the shared secret and the person's
email in headers. An item's own body never names its owner.
"""
import datetime as dt
import hmac
import http.client
import http.server
import json
import os
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

import guard
import intake
import item as items
import kevin
import reader
import settings
import store

HOST = os.environ.get("INBOX_HTTP_HOST", "127.0.0.1")
PORT = int(os.environ.get("INBOX_HTTP_PORT", "9650"))
WHO_AM_I_PATHS = {"librechat": "/api/user", "openwebui": "/api/v1/auths/"}
MAX_BODY = 256 * 1024
MAX_ITEMS_A_DAY = 1000
MEMORIES = "/api/memories"
NOT_USEFUL = "/api/not-useful"
MAX_MEMORY = 2000           # characters, the same limit as in memory-mcp
LOGIN_SECONDS = 60          # how long a checked login is remembered

_logins = {}                # token -> (person, when it was checked)


def words_in(text):
    """The entries of a comma-separated setting, lower case."""
    entries = [entry.strip().lower() for entry in text.split(",")]
    return frozenset(entry for entry in entries if entry)


SOURCES = words_in(os.environ.get("INBOX_SOURCES", "chat,text,email,calendar"))
# Logins of a device that everyone uses. Kevin keeps nothing on his own there.
SHARED_LOGINS = words_in(os.environ.get("INBOX_SHARED_LOGINS", ""))


def person_key(email):
    """A person's key: the whole email address, lower case. "" when it is not
    one address. The same key as in errand-runner and memory-mcp."""
    if not isinstance(email, str):
        return ""
    address = email.strip().lower()
    local, at_sign, domain = address.partition("@")
    if not local or not at_sign or not domain or "@" in domain:
        return ""
    if len(address) > 254 or any(character.isspace() for character in address):
        return ""
    return address


def person_of_service(headers):
    """The person that one of Kevin's services asks for, or "" when the secret
    is wrong. With no secret configured, nobody gets in."""
    sent = headers.get("X-MCP-Secret", "")
    if not settings.TRUSTED_SECRET:
        return ""
    if not hmac.compare_digest(sent.encode(), settings.TRUSTED_SECRET.encode()):
        return ""
    return person_key(headers.get("X-User-Email", ""))


def person_of_login(token):
    """The person behind a chat login, asked from the chat server, or ""."""
    if not token or not settings.CHAT_URL:
        return ""
    known = _logins.get(token)
    if known and time.time() - known[1] < LOGIN_SECONDS:
        return known[0]
    address = settings.CHAT_URL + WHO_AM_I_PATHS[settings.CHAT_SERVER]
    request = urllib.request.Request(address, headers={
        "Authorization": "Bearer " + token, "User-Agent": settings.USER_AGENT})
    try:
        # The address is fixed config, not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=10) as response:
            account = json.load(response)
    except (OSError, ValueError, http.client.HTTPException):
        return ""
    # Open WebUI lets anyone sign up as "pending" until an admin says yes.
    if not isinstance(account, dict) or account.get("role") == "pending":
        return ""
    person = person_key(account.get("email", ""))
    if len(_logins) > 200:
        _logins.clear()
    if person:
        _logins[token] = (person, time.time())
    return person


def person_asking(headers):
    """The person behind this request, or "". A request with a secret is a
    service's, and a wrong secret is never tried as a login."""
    if headers.get("X-MCP-Secret") is not None:
        return person_of_service(headers)
    authorization = headers.get("Authorization", "")
    if authorization.startswith("Bearer "):
        return person_of_login(authorization[len("Bearer "):])
    return ""


def take_item(person, form):
    """POST /api/items -> (status, answer)."""
    now = dt.datetime.now(dt.timezone.utc)
    try:
        item = items.checked(form, SOURCES, now)
    except items.Invalid as problem:
        return 400, {"error": str(problem)}
    if person in SHARED_LOGINS:
        return 200, {"result": intake.OFF}
    if not store.count_arrival(person, now, MAX_ITEMS_A_DAY):
        return 429, {"error": "too many items today, send it later"}
    return 200, {"result": intake.take(person, item, now, settings.TRUSTED_SECRET)}


def switches_of(person):
    """GET /api/switches -> {"email": false, ...}. Each is off until the person
    turns it on."""
    answer = {}
    for source in sorted(SOURCES):
        if person in SHARED_LOGINS:
            answer[source] = False
        else:
            answer[source] = store.switch(person, source)[0]
    return answer


def set_switch(person, form):
    """POST /api/switches -> (status, answer)."""
    if not isinstance(form, dict) or not isinstance(form.get("on"), bool):
        return 400, {"error": 'send {"source": "email", "on": true or false}'}
    source = form.get("source")
    if not isinstance(source, str) or source not in SOURCES:
        return 400, {"error": "'source' must be one of: %s" % ", ".join(sorted(SOURCES))}
    if person in SHARED_LOGINS:
        return 403, {"error": "a shared login has no memory of its own"}
    store.set_switch(person, source, form["on"], dt.datetime.now(dt.timezone.utc))
    return 200, switches_of(person)


def memories_of(person):
    """This person's memories, each with the link to what Kevin read it in."""
    links = store.links_to_memories(person)
    return [{**memory, "link": links.get(memory["name"])}
            for memory in kevin.all_memories(person)]


def ask_memories(question, *arguments):
    """Ask memory-mcp -> (status, answer)."""
    if not kevin.MEMORY_URL:
        return 404, {"error": "no memories here"}
    try:
        return 200, question(*arguments)
    except urllib.error.HTTPError as problem:
        if problem.code == 404:
            return 404, {"error": "not found"}
        return 502, {"error": "the memories do not answer"}
    except (OSError, ValueError, http.client.HTTPException):
        return 502, {"error": "the memories do not answer"}


def answer_memory(person, name, form):
    """POST /api/memories/<name> -> (status, answer)."""
    if not isinstance(form, dict) or not isinstance(form.get("keep"), bool):
        return 400, {"error": 'send {"keep": true or false}'}
    return ask_memories(kevin.answer_memory, person, name, form["keep"])


def write_memory(person, name, form):
    """What the person typed, as a new memory or, with a name, in place of an
    old one -> (status, answer). The guard reads it first."""
    if person in SHARED_LOGINS:
        return 403, {"error": "a shared login has no memory of its own"}
    if not isinstance(form, dict) or not isinstance(form.get("content"), str):
        return 400, {"error": 'send {"content": "the words to remember"}'}
    content = guard.clean(form["content"])
    if not content or len(content) > MAX_MEMORY:
        return 400, {"error": "a memory has 1 to %d characters" % MAX_MEMORY}
    problem = guard.problem_with_memory(content)
    if problem:
        return 422, {"error": problem}
    if name:
        return ask_memories(kevin.change_memory, person, name, content)
    return ask_memories(kevin.write_memory, person, content)


def not_useful(person, reminder_id):
    """POST /api/not-useful/<reminder id> -> (status, answer)."""
    if not store.mark_unwanted(person, reminder_id):
        return 404, {"error": "not found"}
    try:
        kevin.cancel_reminder(person, reminder_id)
    except (OSError, ValueError, http.client.HTTPException):
        return 502, {"error": "noted, but the reminder could not be taken back"}
    return 200, {"ok": True}


def name_after(door, path):
    """The name in <door>/<name>, or "" for another path."""
    if not path.startswith(door + "/"):
        return ""
    return urllib.parse.unquote(path[len(door + "/"):])


class Api(http.server.BaseHTTPRequestHandler):
    server_version = "inbox"
    timeout = 30

    def log_message(self, *args):
        """Nothing: a request line can say whose item came when."""

    def _send(self, status, answer):
        raw = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _form(self):
        """The JSON body, or None after an error was sent."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._send(413, {"error": "the body is too large or has no length"})
            return None
        try:
            return json.loads(self.rfile.read(length))
        except ValueError:
            self._send(400, {"error": "the body is not JSON"})
            return None

    def do_GET(self):
        if self.path == "/healthz":
            return self._send(200, {"ok": True})
        person = person_asking(self.headers)
        if not person:
            return self._send(401, {"error": "sign in again"})
        if self.path == "/api/switches":
            return self._send(200, switches_of(person))
        if self.path == "/api/held":
            return self._send(200, store.held(person))
        if self.path == MEMORIES:
            return self._send(*ask_memories(memories_of, person))
        return self._send(404, {"error": "not found"})

    def do_POST(self):
        person = person_asking(self.headers)
        if not person:
            return self._send(401, {"error": "sign in again"})
        memory_name = name_after(MEMORIES, self.path)
        reminder_id = name_after(NOT_USEFUL, self.path)
        if reminder_id:
            return self._send(*not_useful(person, reminder_id))
        if self.path not in ("/api/items", "/api/switches", MEMORIES) and not memory_name:
            return self._send(404, {"error": "not found"})
        form = self._form()
        if form is None:
            return None
        if self.path == "/api/items":
            return self._send(*take_item(person, form))
        if memory_name:
            return self._send(*answer_memory(person, memory_name, form))
        if self.path == MEMORIES:
            return self._send(*write_memory(person, "", form))
        return self._send(*set_switch(person, form))

    def do_PUT(self):
        person = person_asking(self.headers)
        if not person:
            return self._send(401, {"error": "sign in again"})
        memory_name = name_after(MEMORIES, self.path)
        if not memory_name:
            return self._send(404, {"error": "not found"})
        form = self._form()
        if form is None:
            return None
        return self._send(*write_memory(person, memory_name, form))

    def do_DELETE(self):
        person = person_asking(self.headers)
        if not person:
            return self._send(401, {"error": "sign in again"})
        memory_name = name_after(MEMORIES, self.path)
        if not memory_name:
            return self._send(404, {"error": "not found"})
        return self._send(*ask_memories(kevin.delete_memory, person, memory_name))


def forget_old_items():
    """Runs for ever: once an hour, drop the words that are a week old."""
    while True:
        try:
            store.forget_old(dt.datetime.now(dt.timezone.utc))
        except Exception:  # noqa: BLE001 -- a failed pass must not end the next ones
            traceback.print_exc()
        time.sleep(3600)


def main():
    if settings.CHAT_SERVER not in WHO_AM_I_PATHS:
        raise SystemExit("CHAT_SERVER must be one of: %s" % ", ".join(WHO_AM_I_PATHS))
    if not settings.TRUSTED_SECRET:
        raise SystemExit("MCP_TRUSTED_SECRET is not set")
    store.init()
    threading.Thread(target=forget_old_items, daemon=True).start()
    if kevin.is_configured():
        threading.Thread(target=reader.loop, daemon=True).start()
    else:
        print("inbox: no reader set up, so items wait", flush=True)
    http.server.ThreadingHTTPServer((HOST, PORT), Api).serve_forever()


if __name__ == "__main__":
    main()
