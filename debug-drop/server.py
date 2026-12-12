"""debug-drop -- keeps the debug reports that the Kevin apps send.

Two apps send here, and each names itself: "kind": "kevin-texts-debug"
(kevin-texts DebugData.kt) or "kevin-email-debug" (kevin-email
app/lib/platform/debug_report.dart). Any other kind, or none, is refused. A
Kevin Email report is refused if any key in it, in any spelling, is a mail
field (subject, body, from, to and the like): the app sends ids, counts and
its own log lines only, and this is the second wall behind that rule.

A person taps "Send debugging data" in the app. The app sends one JSON report
here. Nothing is sent on its own.

  POST /api/debug/upload           the app. Its Kevin login (Bearer) is
                                   checked with the chat server (GET
                                   /api/user), as the errand runner does.
                                   No signing secret is shared with us.
  GET  /api/debug/reports          the owner: the list of reports.
  GET  /api/debug/reports/<name>   the owner: one report.
  GET  /health                     kubelet.

The two GETs need the read key in the X-Read-Key header. Only its SHA-256
is here (READ_KEY_SHA256); the key itself is on the owner's computer. An
operator can also close the read door to other devices at the ingress.

A report is metadata the app made: ids, dates, types, sizes, hashed phone
numbers, the app's own log lines. No message words and no pictures. This
service does not trust that: it stores the JSON as data and never runs it.

Limits: 2 MB a report, 20 reports a person a day, 200 MB in all. A report is
deleted after 30 days.
"""
import hashlib
import hmac
import http.server
import json
import os
import re
import threading
import time
import urllib.request

DATA = os.environ.get("DATA_DIR", "/data/reports")
CHAT_URL = os.environ.get("CHAT_URL", "").rstrip("/")
READ_KEY_SHA256 = os.environ.get("READ_KEY_SHA256", "").strip().lower()
PORT = int(os.environ.get("PORT", "9900"))

MAX_REPORT = 2 * 1024 * 1024
MAX_PER_DAY = 20
MAX_TOTAL = 200 * 1024 * 1024
KEEP_DAYS = 30
APPS = ("kevin-texts", "kevin-email")
# Each app names itself in "kind". A report with any other kind, or none, is
# refused, so the mail rule below can't be skipped by leaving "kind" out.
KINDS = {"kevin-texts-debug": "kevin-texts", "kevin-email-debug": "kevin-email"}
# Keys a Kevin Email report must never hold, at any depth. Compared after
# key_words(), so replyTo, reply-to and REPLY_TO are all "replyto".
MAIL_KEYS = frozenset(("from", "to", "cc", "bcc", "text", "html", "summary", "draft", "drafts"))
# Any key that CONTAINS one of these is a mail field too (bodyText, toAddresses).
MAIL_KEY_PARTS = ("subject", "body", "snippet", "address", "email", "sender",
                  "recipient", "replyto", "attachment", "filename")
NAME = re.compile(r"\d{8}T\d{6}Z-[0-9a-f]{8}-[0-9a-f]{6}\.json")

# The chat server refuses clients that are not a browser (as errand-runner).
UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/130.0.0.0 Safari/537.36")

_lock = threading.Lock()
_logins = {}


def who_is(token, ask=None):
    """The email behind a Kevin login, or None. Cached for a minute."""
    if not token or not CHAT_URL:
        return None
    hit = _logins.get(token)
    if hit and time.time() - hit[1] < 60:
        return hit[0]
    ask = ask or _ask_chat
    email = ask(token)
    if len(_logins) > 200:
        _logins.clear()
    if email:
        _logins[token] = (email, time.time())
    return email


def _ask_chat(token):
    req = urllib.request.Request(CHAT_URL + "/api/user", headers={
        "Authorization": "Bearer " + token, "User-Agent": UA})
    try:
        # CHAT_URL is fixed config, not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        with urllib.request.urlopen(req, timeout=10) as r:
            email = json.load(r).get("email", "")
    except (OSError, ValueError, AttributeError):
        return None
    return email if isinstance(email, str) and "@" in email else None


def read_key_ok(key):
    """True if `key` is the read key. Constant time; no key set means no."""
    if not READ_KEY_SHA256 or not key:
        return False
    got = hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()
    return hmac.compare_digest(got, READ_KEY_SHA256)


def person(email):
    """A short, steady tag for a person, so a file name holds no email."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()[:8]


def prune(now=None):
    """Delete reports older than KEEP_DAYS."""
    now = now or time.time()
    for name in _names():
        path = os.path.join(DATA, name)
        try:
            if now - os.path.getmtime(path) > KEEP_DAYS * 86400:
                os.remove(path)
        except OSError:
            pass


def _names():
    try:
        return sorted(n for n in os.listdir(DATA) if NAME.fullmatch(n))
    except OSError:
        return []


def key_words(key):
    """A key in one spelling: lower case, no "_" or "-" (bodyText -> bodytext)."""
    return str(key).lower().replace("_", "").replace("-", "")


def is_mail_key(key):
    """True if a report key names a part of a mail."""
    words = key_words(key)
    if words in MAIL_KEYS:
        return True
    for part in MAIL_KEY_PARTS:
        if part in words:
            return True
    return False


MAX_DEPTH = 50


def too_deep(obj):
    """True if the JSON nests more than MAX_DEPTH levels. A loop, not recursion,
    so a deep report can't hit Python's recursion limit here."""
    stack = [(obj, 0)]
    while stack:
        item, depth = stack.pop()
        if depth > MAX_DEPTH:
            return True
        if isinstance(item, dict):
            children = item.values()
        elif isinstance(item, list):
            children = item
        else:
            continue
        for child in children:
            stack.append((child, depth + 1))
    return False


def mail_field_in(obj):
    """The first mail field found in a Kevin Email report, or None. The report
    was already checked with too_deep()."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if is_mail_key(k):
                return str(k)
            hit = mail_field_in(v)
            if hit:
                return hit
    elif isinstance(obj, list):
        for v in obj:
            hit = mail_field_in(v)
            if hit:
                return hit
    return None


def save(email, body, now=None):
    """Store one report. Returns (status, message)."""
    now = now or time.time()
    if len(body) > MAX_REPORT:
        return 413, "report too big"
    # Parse AND encode in memory first. Very deep JSON can pass json.loads
    # and still fail in json.dumps (RecursionError); it must fail here, with
    # nothing on disk, not halfway through writing a file.
    try:
        report = json.loads(body)
        if not isinstance(report, dict):
            return 400, "report is not a JSON object"
        if too_deep(report):
            return 400, "report nests too deep"
        app = KINDS.get(report.get("kind"))
        if app is None:
            return 400, "report has no known kind"
        if app == "kevin-email" and mail_field_in(report):
            return 400, "a Kevin Email report must not hold mail fields"
        data = json.dumps({"received": int(now), "from": email, "app": app,
                           "report": report})
    except (ValueError, RecursionError):
        return 400, "report is not usable JSON"
    tag = person(email)
    day = time.strftime("%Y%m%d", time.gmtime(now))
    with _lock:
        prune(now)
        names = _names()
        if sum(1 for n in names if n.startswith(day) and ("-%s-" % tag) in n) >= MAX_PER_DAY:
            return 429, "too many reports today"
        total = sum(os.path.getsize(os.path.join(DATA, n)) for n in names)
        if total + len(data) > MAX_TOTAL:
            return 507, "debug store is full"
        name = "%s-%s-%s.json" % (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now)),
                                 tag, os.urandom(3).hex())
        tmp = os.path.join(DATA, "." + name + ".tmp")
        try:
            with open(tmp, "w") as f:
                f.write(data)
            os.replace(tmp, os.path.join(DATA, name))
        except OSError:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return 507, "report could not be stored"
    return 201, name


def _app_of(path):
    """The app a stored report came from (older files have no field)."""
    try:
        with open(path) as f:
            return json.load(f).get("app", "kevin-texts")
    except (OSError, ValueError, AttributeError):
        return "unknown"


class Api(http.server.BaseHTTPRequestHandler):
    server_version = "debug-drop"

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/health":
            return self._send(200, {"ok": True})
        if not path.startswith("/api/debug/reports"):
            return self._send(404, {"error": "not found"})
        if not read_key_ok(self.headers.get("X-Read-Key", "")):
            return self._send(403, {"error": "read key needed"})
        # Never show a report past its 30 days, even if the hourly prune has
        # not run yet.
        with _lock:
            prune()
        if path in ("/api/debug/reports", "/api/debug/reports/"):
            items = []
            for n in reversed(_names()):
                p = os.path.join(DATA, n)
                try:
                    items.append({"name": n, "size": os.path.getsize(p),
                                  "app": _app_of(p)})
                except OSError:
                    pass
            return self._send(200, {"reports": items})
        name = path[len("/api/debug/reports/"):]
        if not NAME.fullmatch(name):
            return self._send(404, {"error": "not found"})
        try:
            with open(os.path.join(DATA, name)) as f:
                return self._send(200, json.load(f))
        except (OSError, ValueError):
            return self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path.split("?", 1)[0] != "/api/debug/upload":
            return self._send(404, {"error": "not found"})
        auth = self.headers.get("Authorization", "")
        email = who_is(auth[7:] if auth.startswith("Bearer ") else "")
        if not email:
            return self._send(401, {"error": "sign in to Kevin first"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = -1
        if size < 0:
            return self._send(400, {"error": "bad length"})
        if size > MAX_REPORT:
            return self._send(413, {"error": "report too big"})
        body = self.rfile.read(size)
        code, msg = save(email, body)
        return self._send(code, {"name": msg} if code == 201 else {"error": msg})


def _prune_hourly():
    while True:
        with _lock:
            prune()
        time.sleep(3600)


def main():
    os.makedirs(DATA, exist_ok=True)
    # Old reports go after 30 days even when nobody uploads or reads.
    threading.Thread(target=_prune_hourly, daemon=True).start()
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Api)
    server.serve_forever()


if __name__ == "__main__":
    main()
