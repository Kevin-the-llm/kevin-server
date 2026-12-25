"""web-guard: the chat's web tools, without made-up addresses.

The chat model reads web pages that strangers wrote, and it also knows
private things (memories, the house). A page can tell it to put those in a
web address and open it. The chat server reaches the search tool only through
this proxy, which stops that.

Rules (Python decides, no model is asked):
  * No valid shared secret, or no account: refused.
  * Only two tools exist: the web search and the page reader.
  * A page is opened only when its whole address came from this person's own
    search in the last hour, or from a message this person wrote in this chat.
    An address the model wrote or changed itself is refused.
  * Search words that start with "!" are taken out. They are commands to the
    search engine, and some make it open an address.
  * Batches and every other MCP method are refused, so nothing hides there.

Not covered: the words of a search still go to the search engines.
"""
import hmac
import http.client
import http.server
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

HOST = os.environ.get("WEB_GUARD_HOST", "0.0.0.0")
PORT = int(os.environ.get("WEB_GUARD_PORT", "9210"))
SEARCH_URL = os.environ.get("SEARCH_MCP_URL", "")   # like http://search-mcp:9200/mcp
# The chat server's helper that finds links in a person's own messages.
# Empty when the chat server has none: then only search results open.
LINKS_URL = os.environ.get("LINKS_URL", "").rstrip("/")
SECRET = os.environ.get("MCP_TRUSTED_SECRET", "")

SEARCH_TOOL = "searxng_web_search"
READ_TOOL = "web_url_read"
ALLOWED_TOOLS = (SEARCH_TOOL, READ_TOOL)
# "engines" is left out: one engine (TinEye) downloads the address it is asked for.
SEARCH_ARGUMENTS = ("query", "pageno", "time_range", "language", "safesearch",
                    "min_score", "num_results", "categories")
ALLOWED_METHODS = ("initialize", "ping", "tools/list", "tools/call")

REMEMBER_SECONDS = 60 * 60
MAX_ADDRESSES_PER_PERSON = 500
MAX_PEOPLE = 200
MAX_BODY = 1024 * 1024
PASS_UP = ("content-type", "accept", "mcp-session-id", "mcp-protocol-version")
PASS_DOWN = ("content-type", "mcp-session-id", "cache-control")
NOT_OPENED = "Not opened: this link is not from a search or from the user. Search for the page first"
NO_SEARCH_WORDS = 'Not searched: use plain words. Words that start with "!" are not allowed.'


def clean_address(address):
    """The address in one fixed form, so that equal addresses compare equal.
    "" when it is not a normal web address. The part after # is never sent to
    a site, so it is left out."""
    if not isinstance(address, str):
        return ""
    try:
        parts = urllib.parse.urlsplit(address.strip())
    except ValueError:
        return ""
    if parts.scheme.lower() not in ("http", "https") or not parts.netloc:
        return ""
    return urllib.parse.urlunsplit(
        (parts.scheme.lower(), parts.netloc.lower(), parts.path or "/", parts.query, ""))


class FoundAddresses:
    """The addresses each person's searches found, for one hour."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.people = {}   # person -> {address: time it was found}

    def add(self, person, addresses):
        """Remembers what a search of this person found."""
        now = self.clock()
        with self.lock:
            # Taken out and put back, so the first person is the one idle longest.
            found = self.people.pop(person, {})
            for address in addresses:
                cleaned = clean_address(address)
                if cleaned:
                    found.pop(cleaned, None)
                    found[cleaned] = now
            while len(found) > MAX_ADDRESSES_PER_PERSON:
                del found[next(iter(found))]
            self.people[person] = found
            while len(self.people) > MAX_PEOPLE:
                del self.people[next(iter(self.people))]

    def has(self, person, cleaned):
        """True when this person's searches found the address in the last hour."""
        with self.lock:
            found_at = self.people.get(person, {}).get(cleaned)
        return found_at is not None and self.clock() - found_at < REMEMBER_SECONDS


FOUND = FoundAddresses()


def person_asking(headers):
    """The account that asks, or "" when the caller is not proven. `headers`
    is a dict with lower-case names."""
    sent = headers.get("x-mcp-secret", "")
    if not sent or not SECRET or not hmac.compare_digest(sent.encode(), SECRET.encode()):
        return ""
    email = headers.get("x-user-email", "").strip().lower()
    # "{{" is a placeholder the chat server did not fill in.
    if "@" not in email or "{{" in email:
        return ""
    return email


def links_from_user(headers):
    """The links this person wrote in this chat. Empty when the lookup fails."""
    user_id = headers.get("x-user-id", "").strip()
    message_id = headers.get("x-message-id", "").strip()
    if not LINKS_URL or not user_id or not message_id:
        return []
    question = urllib.parse.urlencode({"message": message_id})
    request = urllib.request.Request(LINKS_URL + "/links?" + question, headers={
        "X-MCP-Secret": SECRET, "X-User-Id": user_id})
    try:
        # The host is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=15) as response:
            links = json.loads(response.read(MAX_BODY)).get("links")
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return []
    return links if isinstance(links, list) else []


def may_open(address, person, headers, user_links):
    """True when a search found this address or the person wrote it."""
    cleaned = clean_address(address)
    if not cleaned:
        return False
    if FOUND.has(person, cleaned):
        return True
    return cleaned in [clean_address(link) for link in user_links(headers)]


def messages_in(raw, content_type):
    """The JSON-RPC messages in an answer: plain JSON or an event stream."""
    text = raw.decode("utf-8", "replace")
    pieces = [text]
    if "text/event-stream" in (content_type or ""):
        # Not splitlines(): it also cuts at odd characters inside a result.
        pieces = [line[5:] for line in text.split("\n") if line.startswith("data:")]
    messages = []
    for piece in pieces:
        try:
            message = json.loads(piece)
        except ValueError:
            continue
        if isinstance(message, dict):
            messages.append(message)
    return messages


def answer_to(messages, request_id):
    """The one message that answers this request, or None."""
    for message in messages:
        if message.get("id") == request_id and ("result" in message or "error" in message):
            return message
    return None


def addresses_in_search(message):
    """The address of each search result. Only the `url` fields count: titles
    and descriptions can repeat words the model put in the search."""
    result = message.get("result")
    content = result.get("content") if isinstance(result, dict) else None
    addresses = []
    for part in content if isinstance(content, list) else []:
        try:
            found = json.loads(part["text"])["results"]
            addresses += [item["url"] for item in found]
        except (KeyError, TypeError, ValueError):
            continue   # an error text, not a list of results
    return addresses


def keep_allowed_tools(message):
    """Takes every tool but the two allowed ones out of a tools/list answer."""
    result = message.get("result")
    if not isinstance(result, dict):
        return message
    allowed = []
    tools = result.get("tools")
    for tool in tools if isinstance(tools, list) else []:
        if isinstance(tool, dict) and tool.get("name") in ALLOWED_TOOLS:
            allowed.append(tool)
    result["tools"] = allowed
    return message


def json_answer(status, body):
    """A JSON answer this proxy makes itself."""
    return status, {"Content-Type": "application/json"}, json.dumps(body).encode()


def rpc_error(request_id, text):
    """A JSON-RPC error: this method is not offered."""
    return json_answer(200, {"jsonrpc": "2.0", "id": request_id,
                             "error": {"code": -32601, "message": text}})


def tool_refused(request_id, text):
    """A tool answer the model can read and pass on."""
    return json_answer(200, {"jsonrpc": "2.0", "id": request_id, "result": {
        "content": [{"type": "text", "text": text}], "isError": True}})


def forward(body, headers, method="POST"):
    """-> (status, headers, body) from the search tool."""
    up = {name: value for name, value in headers.items() if name in PASS_UP}
    request = urllib.request.Request(SEARCH_URL, data=body, method=method, headers=up)
    try:
        # The URL is fixed config (env), not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers or {}), error.read()
    except (OSError, http.client.HTTPException) as error:   # down, too slow or cut off: say so
        return json_answer(502, {"error": "The search tool did not answer (%s)" % type(error).__name__})


def send_and_read(message, headers, send):
    """Sends one request -> (status, headers, raw body, its answer or None)."""
    status, answer_headers, raw = send(json.dumps(message).encode(), headers)
    content_type = answer_headers.get("Content-Type") or answer_headers.get("content-type")
    return status, answer_headers, raw, answer_to(messages_in(raw, content_type), message.get("id"))


def list_tools(message, headers, send):
    """tools/list, with only the two allowed tools in the answer."""
    status, answer_headers, raw, answer = send_and_read(message, headers, send)
    if answer is None:
        return status, answer_headers, b"" if status == 200 else raw
    return json_answer(status, keep_allowed_tools(answer))


def plain_words(query):
    """The search words without the ones that are commands. "!!w3v ADDRESS"
    makes SearXNG send the reader to a service that opens ADDRESS."""
    if not isinstance(query, str):
        return ""
    # The same split as SearXNG's own, so no command is missed.
    words = re.split(r"\s+", query)
    return " ".join(word for word in words if word and not word.startswith("!"))


def search(message, arguments, person, headers, send):
    """A web search. Its result addresses are remembered for this person."""
    query = plain_words(arguments.get("query"))
    if not query:
        return tool_refused(message.get("id"), NO_SEARCH_WORDS)
    arguments = {name: arguments[name] for name in SEARCH_ARGUMENTS if name in arguments}
    # JSON, because in plain text a description could pass for an address.
    arguments.update(query=query, response_format="json", result_detail="compact")
    message = dict(message, params={"name": SEARCH_TOOL, "arguments": arguments})
    status, answer_headers, raw, answer = send_and_read(message, headers, send)
    if status == 200 and answer is not None:
        FOUND.add(person, addresses_in_search(answer))
    return status, answer_headers, raw


def not_opened_text():
    """What the model reads when a page stays shut. It offers pasting only
    where a pasted link can work."""
    if LINKS_URL:
        return NOT_OPENED + ", or ask the user to paste the link."
    return NOT_OPENED + "."


def read_page(message, arguments, person, headers, send, user_links):
    """Opens a page, if a search found it or the person wrote its address."""
    address = arguments.get("url")
    if not may_open(address, person, headers, user_links):
        return tool_refused(message.get("id"), not_opened_text())
    arguments = dict(arguments, url=clean_address(address))
    message = dict(message, params={"name": READ_TOOL, "arguments": arguments})
    return send(json.dumps(message).encode(), headers)


def handle(body, headers, send=forward, user_links=links_from_user):
    """One POST from the chat server. -> (status, headers, body)."""
    person = person_asking(headers)
    if not person:
        return json_answer(401, {"error": "Not allowed: this caller did not prove who it is"})
    try:
        message = json.loads(body or b"null")
    except ValueError:
        return json_answer(400, {"error": "not JSON"})
    if not isinstance(message, dict):
        return json_answer(400, {"error": "batches are not allowed"})

    # Written again from the parsed message everywhere below, so the search
    # tool never sees a second key or other text that was not checked here.
    method = message.get("method")
    if isinstance(method, str) and method.startswith("notifications/"):
        return send(json.dumps(message).encode(), headers)
    if method not in ALLOWED_METHODS:
        return rpc_error(message.get("id"), "This method is not offered here")
    if method == "tools/list":
        return list_tools(message, headers, send)
    if method != "tools/call":
        return send(json.dumps(message).encode(), headers)

    params = message.get("params")
    arguments = params.get("arguments") if isinstance(params, dict) else None
    if not isinstance(arguments, dict):
        return json_answer(400, {"error": "tools/call needs a name and arguments"})
    if params.get("name") == SEARCH_TOOL:
        return search(message, arguments, person, headers, send)
    if params.get("name") == READ_TOOL:
        return read_page(message, arguments, person, headers, send, user_links)
    return tool_refused(message.get("id"), "Not allowed: this tool is not offered here.")


class Handler(http.server.BaseHTTPRequestHandler):
    def _headers(self):
        return {name.lower(): value for name, value in self.headers.items()}

    def do_POST(self):  # noqa: N802
        if self.path.split("?")[0] != "/mcp":
            return self._reply(404, {}, b"")
        try:
            # Never below 0: read(-1) would read until the caller hangs up.
            length = max(0, int(self.headers.get("Content-Length") or 0))
        except ValueError:
            length = 0
        if length > MAX_BODY:
            return self._reply(413, {}, b"")
        self._reply(*handle(self.rfile.read(length), self._headers()))

    def do_GET(self):  # noqa: N802
        if self.path == "/healthz":
            return self._reply(200, {"Content-Type": "text/plain"}, b"ok")
        # No server-to-client stream: nothing here needs one.
        self._reply(405, {}, b"")

    def do_DELETE(self):  # noqa: N802
        """The chat server ends its session; the search tool can free it."""
        headers = self._headers()
        if self.path.split("?")[0] != "/mcp" or not person_asking(headers):
            return self._reply(401, {}, b"")
        self._reply(*forward(None, headers, method="DELETE"))

    def _reply(self, status, headers, body):
        self.send_response(status)
        for name, value in headers.items():
            if name.lower() in PASS_DOWN:
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass   # no request log: it would carry who searched for what


if __name__ == "__main__":
    if not (SEARCH_URL and SECRET):
        raise SystemExit("web-guard: SEARCH_MCP_URL and MCP_TRUSTED_SECRET must be set")
    http.server.ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
