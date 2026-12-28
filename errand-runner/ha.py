"""ha.py -- the few things the errand runner may do in Home Assistant.

A Home Assistant token can call any service in the house. So this file is the
fence: it names two entities, the assistant's OWN to-do list and its OWN
calendar, and offers only these calls. Nothing else in the errand runner
holds the token.

One more call, for the app's quick asks (quick.py): one sentence to Home
Assistant's BUILT-IN Assist agent (named, so never an AI agent that may be
the default). That agent reaches only what is exposed to Assist, the same
set the chat's Home Assistant tools see. When the sentence starts a script,
quick.py runs that script here instead, to hear how it went (run_script).
"""
import base64
import datetime as dt
import json
import os
import socket
import struct
import urllib.error
import urllib.parse
import urllib.request

URL = os.environ.get("HA_URL", "").rstrip("/")
TOKEN = os.environ.get("HA_TOKEN", "")
TODO = os.environ.get("ERRAND_TODO", "todo.assistant")
CALENDAR = os.environ.get("ERRAND_CALENDAR", "calendar.assistant")


class Unavailable(RuntimeError):
    """Home Assistant did not answer, or is not set up for errands."""


def _call(method, path, body=None):
    if not URL or not TOKEN:
        raise Unavailable("Home Assistant is not connected to the errand runner.")
    req = urllib.request.Request(
        URL + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": "Bearer " + TOKEN,
                 "Content-Type": "application/json"})
    try:
        # The URL is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
    except OSError as e:
        raise Unavailable("Home Assistant did not answer (%s)." % e) from None
    try:
        return json.loads(raw) if raw else None
    except ValueError:
        raise Unavailable("Home Assistant gave an answer that is not JSON.") from None


def raw(method, path, body=None, headers=None):
    """One call with a body of bytes. -> (content type, the bytes that came
    back). For sound, which is not JSON in either direction."""
    if not URL or not TOKEN:
        raise Unavailable("Home Assistant is not connected to the errand runner.")
    req = urllib.request.Request(
        URL + path, method=method, data=body,
        headers=dict({"Authorization": "Bearer " + TOKEN}, **(headers or {})))
    try:
        # The URL is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.headers.get("Content-Type", ""), r.read()
    except OSError as e:
        raise Unavailable("Home Assistant did not answer (%s)." % e) from None


def location():
    c = _call("GET", "/api/config")
    return float(c["latitude"]), float(c["longitude"])


def events(start, end):
    q = urllib.parse.urlencode({"start": start.isoformat(), "end": end.isoformat()})
    out = []
    for ev in _call("GET", "/api/calendars/%s?%s" % (CALENDAR, q)) or []:
        s = ev.get("start") or {}
        out.append({"uid": ev.get("uid"), "summary": ev.get("summary"),
                    "start": s.get("dateTime") or s.get("date")})
    return out


def todos():
    """The names of the open items on the assistant's to-do list."""
    return [str(item.get("summary", "")) for item in open_items()]


def open_items():
    """The open items as Home Assistant has them: `uid`, `summary`, and when they
    are set `due` and `description`."""
    res = _call("POST", "/api/services/todo/get_items?return_response",
                {"entity_id": TODO, "status": ["needs_action"]}) or {}
    return ((res.get("service_response") or {}).get(TODO) or {}).get("items") or []


def add_todo(item, due=None):
    body = {"entity_id": TODO, "item": item}
    if due:
        body["due_date"] = due
    _call("POST", "/api/services/todo/add_item", body)


def remove_todo(item):
    _call("POST", "/api/services/todo/remove_item",
          {"entity_id": TODO, "item": item})


def add_event(summary, start, end=None, description=""):
    end = end or start + dt.timedelta(hours=1)
    body = {"entity_id": CALENDAR, "summary": summary,
            "start_date_time": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end_date_time": end.strftime("%Y-%m-%d %H:%M:%S")}
    if description:
        body["description"] = description
    _call("POST", "/api/services/calendar/create_event", body)


# --- delete one event ----------------------------------------------------------
# Home Assistant has no REST call that deletes a calendar event; only its
# websocket has one. This is the smallest websocket client that can ask for
# it: log in, send one command, read one answer. No extra package.

def _frame(text):
    data = text.encode()
    n, mask = len(data), os.urandom(4)
    head = b"\x81" + (bytes([0x80 | n]) if n < 126
                      else b"\xfe" + struct.pack(">H", n))
    return head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data))


def _read(f, n):
    out = f.read(n)
    if len(out) != n:
        raise OSError("connection closed")
    return out


def _message(f):
    """The next text message from the server (pings are skipped)."""
    buf = b""
    while True:
        b0, b1 = _read(f, 2)
        n = b1 & 0x7f
        if n == 126:
            n = struct.unpack(">H", _read(f, 2))[0]
        elif n == 127:
            n = struct.unpack(">Q", _read(f, 8))[0]
        if n > 1 << 20:
            raise OSError("answer too big")
        data = _read(f, n)
        op = b0 & 0x0f
        if op == 8:
            raise OSError("connection closed")
        if op in (0, 1):
            buf += data
            if b0 & 0x80:
                return json.loads(buf.decode())


def _command(cmd, wait=20):
    """Send one websocket command to Home Assistant; return its `result`.
    `wait`: seconds for the connection, and again for each answer."""
    if not URL or not TOKEN:
        raise Unavailable("Home Assistant is not connected to the errand runner.")
    u = urllib.parse.urlsplit(URL)
    if u.scheme != "http":
        raise Unavailable("Home Assistant must be reached over plain http here.")
    try:
        with socket.create_connection((u.hostname, u.port or 80), wait) as s:
            f = s.makefile("rb")
            key = base64.b64encode(os.urandom(16)).decode()
            s.sendall(("GET /api/websocket HTTP/1.1\r\nHost: %s\r\n"
                       "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                       "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13"
                       "\r\n\r\n" % (u.netloc, key)).encode())
            if b" 101 " not in f.readline():
                raise OSError("no websocket")
            while f.readline() not in (b"\r\n", b""):
                pass
            _message(f)                                   # auth_required
            s.sendall(_frame(json.dumps({"type": "auth", "access_token": TOKEN})))
            if _message(f).get("type") != "auth_ok":
                raise OSError("login refused")
            s.sendall(_frame(json.dumps(dict(cmd, id=1))))
            while True:
                m = _message(f)
                if m.get("id") == 1 and m.get("type") == "result":
                    break
    except (OSError, ValueError) as e:
        raise Unavailable("Home Assistant did not answer (%s)." % e) from None
    if not m.get("success"):
        raise Unavailable("Home Assistant refused: %s."
                          % (m.get("error") or {}).get("message", "no reason"))
    return m.get("result")


def remove_event(summary, start):
    """Delete the assistant's event with this title and start. Returns False
    when there is no such event (someone removed it already)."""
    t = start.astimezone()
    for ev in events(t, t + dt.timedelta(minutes=1)):
        when = str(ev.get("start") or "")[:16]
        if ev.get("summary") == summary and ev.get("uid") and \
                when == start.strftime("%Y-%m-%dT%H:%M"):
            _command({"type": "calendar/event/delete", "entity_id": CALENDAR,
                      "uid": ev["uid"]})
            return True
    return False


# --- one sentence to the built-in Assist agent, for quick.py -------------------

ASSIST_AGENT = "conversation.home_assistant"
ASSIST_WAIT = 5     # seconds; the app waits longer (lib/api.dart quickPatience)
PREVIEW_WAIT = 2    # seconds; it comes before an assist, in the same patience
SCRIPT_KEY_WAIT = 1  # seconds; it comes just before a script runs


class Late(Unavailable):
    """Home Assistant got the sentence but did not answer in time. It may have
    done it, so the ask must NOT go to the model too (it would run twice)."""


class ScriptFailed(Unavailable):
    """Home Assistant ran the script and it failed. Part of it may have been
    done, so the ask must NOT go to the model too."""


def preview(text):
    """What the built-in agent WOULD do with this sentence, without doing it:
    its "match", "intent" and "targets", or None when it knows no such
    sentence. Raises Unavailable when Home Assistant does not say."""
    result = _command({"type": "conversation/agent/homeassistant/debug",
                       "sentences": [text], "language": "en"}, wait=PREVIEW_WAIT)
    previews = (result or {}).get("results") or [None]
    return previews[0]


def assist(text):
    """-> (answer, response_type, failed targets, error code).

    response_type is "action_done", "query_answer" or "error". For an error,
    the code says which: "no_intent_match" (the agent did not understand the
    sentence), "no_valid_targets" (no such device), "failed_to_handle", ...
    Raises Unavailable when the sentence never reached Home Assistant, and
    Late when it did but no answer came in time.
    """
    if not URL or not TOKEN:
        raise Unavailable("Home Assistant is not connected to the errand runner.")
    req = urllib.request.Request(
        URL + "/api/conversation/process", method="POST",
        data=json.dumps({"text": text, "language": "en",
                         "agent_id": ASSIST_AGENT}).encode(),
        headers={"Authorization": "Bearer " + TOKEN,
                 "Content-Type": "application/json"})
    try:
        # The URL is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=ASSIST_WAIT) as r:
            raw = r.read()
    except urllib.error.URLError as e:
        # Not sent: no connection (urllib wraps every error before sending).
        raise Unavailable("Home Assistant did not answer (%s)." % e) from None
    except (socket.timeout, TimeoutError):
        raise Late("Home Assistant was slow to answer.") from None
    except OSError as e:
        # Sent, then the connection broke: it may have been done.
        raise Late("Home Assistant did not finish answering (%s)." % e) from None
    try:
        r = json.loads(raw) if raw else {}
    except ValueError:
        raise Late("Home Assistant gave an answer that is not JSON.") from None
    res = (r or {}).get("response") or {}
    said = ((res.get("speech") or {}).get("plain") or {}).get("speech") or ""
    data = res.get("data") or {}
    failed = data.get("failed") or []
    code = data.get("code") or ""
    return str(said).strip()[:300], res.get("response_type"), failed, code


def script_key(entity_id):
    """The name a script's service has. It stays the script's own key when a
    person renames the entity. Raises Unavailable; nothing has run then."""
    entry = _command({"type": "config/entity_registry/get", "entity_id": entity_id},
                     wait=SCRIPT_KEY_WAIT)
    key = (entry or {}).get("unique_id")
    if not key:
        raise Unavailable("Home Assistant does not know this script.")
    return key


def run_script(entity_id):
    """Run one script, wait for its end, and return the "answer" it gives in
    its response, or "" when it gives none.

    Raises Unavailable when the ask never reached Home Assistant, ScriptFailed
    when a step of the script failed, and Late when no answer came in time.
    """
    if not URL or not TOKEN:
        raise Unavailable("Home Assistant is not connected to the errand runner.")
    service_name = urllib.parse.quote(script_key(entity_id), safe="")
    req = urllib.request.Request(
        URL + "/api/services/script/" + service_name + "?return_response",
        method="POST", data=b"{}",
        headers={"Authorization": "Bearer " + TOKEN,
                 "Content-Type": "application/json"})
    try:
        # The URL is fixed config (env); the name comes from Home Assistant.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=ASSIST_WAIT) as reply:
            body = json.loads(reply.read())
    except urllib.error.HTTPError as e:
        raise ScriptFailed("The script failed (%s)." % e) from None
    except urllib.error.URLError as e:
        raise Unavailable("Home Assistant did not answer (%s)." % e) from None
    except (OSError, ValueError) as e:
        raise Late("Home Assistant did not finish answering (%s)." % e) from None
    return script_answer(body)


def script_answer(body):
    """The "answer" text in what Home Assistant sent back for a script."""
    response = body.get("service_response") if isinstance(body, dict) else None
    answer = response.get("answer") if isinstance(response, dict) else None
    if not isinstance(answer, str):
        return ""
    return answer.strip()[:300]
