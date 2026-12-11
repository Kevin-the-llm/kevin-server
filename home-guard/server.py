"""home-guard -- the chat's Home Assistant tools, with to-do lists for owners only.

The chat server reaches Home Assistant's MCP server through this small
proxy, not directly. Home Assistant has one token for every chat account, so
it cannot tell who asks. This proxy can: the chat server sends the logged-in
account's email and the shared secret (the same proof memory-mcp and the
errand runner use). The model never writes those headers.

Rules (Python decides, no model is asked):
  * No valid shared secret: refused, nothing reaches Home Assistant.
  * An owner (whole email address in HOME_OWNERS): every tool.
  * Any other account (a guest, a shared account): the to-do
    tools (names starting with "todo__") are left out of the tool list, and
    a call to one is answered "not allowed" here, never sent on.
  * A batch of JSON-RPC calls is refused for non-owners, so a to-do call
    cannot hide inside one.

Everything else passes through unchanged: the same JSON body to Home
Assistant, with the proxy's own Authorization header, and the same answer
back (JSON or an event stream).
"""
import hmac
import http.server
import json
import os
import re
import urllib.error
import urllib.request

HOST = os.environ.get("HOME_GUARD_HOST", "0.0.0.0")
PORT = int(os.environ.get("HOME_GUARD_PORT", "9810"))
HA_URL = os.environ.get("HA_MCP_URL", "")   # like http://homeassistant:8123/api/mcp
HA_TOKEN = os.environ.get("HA_TOKEN", "")
SECRET = os.environ.get("MCP_TRUSTED_SECRET", "")
OWNERS = frozenset(o.strip().lower() for o in os.environ.get("HOME_OWNERS", "").split(",") if o.strip())
BLOCKED_PREFIXES = ("todo__",)
MAX_BODY = 1024 * 1024
# Headers passed on to Home Assistant and back. Nothing else, so the shared
# secret and the user's email never reach Home Assistant.
PASS_UP = ("content-type", "accept", "mcp-session-id", "mcp-protocol-version",
           "last-event-id")
PASS_DOWN = ("content-type", "mcp-session-id", "cache-control")
NOT_ALLOWED = "Not allowed: to-do lists are only for the owners' accounts."


def owner_key(email):
    """A person's key: the whole email address, lower case. "" when it is
    not one address. The part before the @ alone is not a person:
    jane@example.com and jane@other.example are two people."""
    address = (email or "").strip().lower()
    local, at_sign, domain = address.partition("@")
    if not local or not at_sign or not domain or "@" in domain:
        return ""
    if len(address) > 254 or any(character.isspace() for character in address):
        return ""
    return address



def who(headers):
    """("owner" | "other", None), or (None, reason) when the caller is not
    proven. `headers` is a dict with lower-case names."""
    sent = headers.get("x-mcp-secret", "")
    if not sent or not SECRET or not hmac.compare_digest(sent.encode(), SECRET.encode()):
        return None, "this caller did not prove who it is"
    key = owner_key(headers.get("x-user-email", ""))
    return ("owner" if key and key in OWNERS else "other"), None


def blocked(name):
    """True for a to-do tool. Older Home Assistant versions name them without
    the "todo__" prefix (HassListAddItem, todo_get_items), so those count too."""
    if not isinstance(name, str):
        return False
    lower_name = name.lower()
    if lower_name.startswith(BLOCKED_PREFIXES):
        return True
    if lower_name.startswith("todo") or "hasslist" in lower_name:
        return True
    # The shopping list is a to-do list with tools of its own
    # (HassShoppingListAddItem).
    return "shoppinglist" in lower_name


def refuse_call(msg):
    """The answer to a blocked tools/call, made here."""
    return {"jsonrpc": "2.0", "id": msg.get("id"), "result": {
        "content": [{"type": "text", "text": NOT_ALLOWED}], "isError": True}}


def filter_message(msg, method):
    """Takes blocked tools out of a tools/list answer."""
    if method == "tools/list" and isinstance(msg, dict):
        result = msg.get("result")
        tools = result.get("tools") if isinstance(result, dict) else None
        if isinstance(tools, list):
            result["tools"] = [t for t in tools if not (
                not isinstance(t, dict) or blocked(t.get("name")))]
    return msg


def filter_body(raw, content_type, method):
    """A Home Assistant answer for a non-owner, with blocked tools taken out.
    Works for plain JSON and for an event stream of JSON messages."""
    if method != "tools/list":
        return raw
    text = raw.decode("utf-8", "replace")
    if "text/event-stream" in (content_type or ""):
        out = []
        for line in text.split("\n"):
            if line.startswith("data:"):
                try:
                    line = "data: " + json.dumps(
                        filter_message(json.loads(line[5:]), method))
                except ValueError:
                    line = "data: {}"   # unreadable: show nothing rather than all
            out.append(line)
        return "\n".join(out).encode()
    try:
        return json.dumps(filter_message(json.loads(text), method)).encode()
    except ValueError:
        return b"{}"


def forward(body, headers):
    """-> (status, headers, body) from Home Assistant."""
    up = {k: v for k, v in headers.items() if k in PASS_UP}
    up["authorization"] = "Bearer " + HA_TOKEN
    req = urllib.request.Request(HA_URL, data=body, method="POST", headers=up)
    try:
        # The URL is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), e.read()
    except OSError as e:   # down, refused or too slow: say so, do not hang up
        return 502, {"Content-Type": "application/json"}, json.dumps(
            {"error": "Home Assistant did not answer (%s)" % type(e).__name__}).encode()


def handle(body, headers, send=forward):
    """One POST from the chat server. -> (status, headers, body)."""
    role, why = who(headers)
    if role is None:
        return 401, {"Content-Type": "application/json"}, json.dumps(
            {"error": "Not allowed: " + why}).encode()
    if role == "owner":
        return send(body, headers)
    try:
        msg = json.loads(body or b"null")
    except ValueError:
        return 400, {"Content-Type": "application/json"}, b'{"error":"not JSON"}'
    if not isinstance(msg, dict):
        return 400, {"Content-Type": "application/json"}, json.dumps(
            {"error": "batches are not allowed for this account"}).encode()
    method = msg.get("method")
    params = msg.get("params")
    if method == "tools/call" and not isinstance(params, dict):
        return 400, {"Content-Type": "application/json"}, json.dumps(
            {"error": "tools/call needs params as an object"}).encode()
    if method == "tools/call" and blocked(params.get("name")):
        return 200, {"Content-Type": "application/json"}, json.dumps(
            refuse_call(msg)).encode()
    status, h, raw = send(body, headers)
    if status == 200:
        raw = filter_body(raw, h.get("Content-Type") or h.get("content-type"), method)
    return status, h, raw


class Handler(http.server.BaseHTTPRequestHandler):
    def _headers(self):
        return {k.lower(): v for k, v in self.headers.items()}

    def do_POST(self):  # noqa: N802
        if self.path.split("?")[0] != "/mcp":
            return self._reply(404, {}, b"")
        try:
            # Never below 0: read(-1) would read until the caller hangs up.
            n = max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            n = 0
        if n > MAX_BODY:
            return self._reply(413, {}, b"")
        status, h, raw = handle(self.rfile.read(n), self._headers())
        self._reply(status, h, raw)

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            return self._reply(200, {"Content-Type": "text/plain"}, b"ok")
        # No server-to-client stream: Home Assistant does not offer one.
        self._reply(405, {}, b"")

    def do_DELETE(self):  # noqa: N802
        self._reply(405, {}, b"")

    def _reply(self, status, h, raw):
        self.send_response(status)
        for k, v in h.items():
            if k.lower() in PASS_DOWN:
                self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, fmt, *args):
        pass   # no request log: it would carry who asked what


if __name__ == "__main__":
    if not (HA_URL and HA_TOKEN and SECRET):
        raise SystemExit("home-guard: HA_MCP_URL, HA_TOKEN and MCP_TRUSTED_SECRET must be set")
    http.server.ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
