"""worker.py -- looks at every due errand, once a minute.

For each errand: ask the guard, take the look (checks.py), write down what
happened (store.activity), and plan the next look. One errand that fails never
stops the others. Every pass writes a "worker-beat" row; the staleness alert
watches for that row going missing.
"""
import datetime as dt
import http.client
import json
import os
import ssl
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

import checks
import forecast
import guard
import ha
import people
import push
import store
import weather

OWNERS = people.OWNERS

MAX_BYTES = 2 * 1024 * 1024
UA = "home-errand-runner/1.0"
NWS = "https://api.weather.gov"
# Unset in prod. A QA run has no internet, so it sets this to its fake
# weather service: an address the operator chose, never user input.
WEATHER_URL = os.environ.get("WEATHER_URL", "").rstrip("/")
READER_URL = os.environ.get("MEMORY_READER_URL", "")  # memory-mcp, reader mode
MEMORY_URL = os.environ.get("MEMORY_URL", "")         # full memory-mcp (trusted)


class Blocked(RuntimeError):
    """The guard said no (or "ask a person first")."""

    def __init__(self, verdict, host, reason):
        super().__init__(reason)
        self.verdict, self.host = verdict, host


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def refuse_private_peer(sock):
    """Close `sock` and raise when it is connected to a private address.

    The guard looks a name up before the fetch, and the fetch looks it up
    again. A name that changes its answer in between is caught here.
    """
    peer_address = sock.getpeername()[0]
    if not guard.is_public(peer_address):
        sock.close()
        raise OSError("the name now points into a private network")


class _PublicOnlyHTTPConnection(http.client.HTTPConnection):
    def connect(self):
        super().connect()
        refuse_private_peer(self.sock)


class _PublicOnlyHTTPSConnection(http.client.HTTPSConnection):
    def connect(self):
        """As HTTPSConnection.connect, with the peer check before TLS starts."""
        http.client.HTTPConnection.connect(self)
        refuse_private_peer(self.sock)
        self.sock = self._context.wrap_socket(self.sock,
                                              server_hostname=self.host)


class _PublicOnlyHTTPHandler(urllib.request.HTTPHandler):
    def http_open(self, request):
        return self.do_open(_PublicOnlyHTTPConnection, request)


class _PublicOnlyHTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_PublicOnlyHTTPSConnection, request,
                            context=_tls_context)


_tls_context = ssl.create_default_context()
# For pages a person or a model named. No proxy: the peer must be the site.
_public_opener = urllib.request.build_opener(
    urllib.request.ProxyHandler({}), _NoRedirect,
    _PublicOnlyHTTPHandler, _PublicOnlyHTTPSHandler)


def fetch(url, approved, timeout=20):
    """The text of a public web page. Every hop of a redirect goes through the
    guard again, so a public page cannot bounce the runner into the house."""
    for hop in range(4):
        verdict, reason = guard.decide({"type": "fetch", "url": url}, approved)
        if verdict != guard.ALLOW:
            # A redirect to a site nobody approved is refused, not asked about:
            # the person approved the first site, not wherever it points.
            raise Blocked(verdict if hop == 0 else guard.DENY,
                          guard.host_of(url), reason)
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        try:
            with _public_opener.open(req, timeout=timeout) as r:
                return r.read(MAX_BYTES).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            where = e.headers.get("Location") if e.code in (301, 302, 303, 307, 308) else None
            if not where:
                raise
            url = urllib.parse.urljoin(url, where)
    raise Blocked(guard.DENY, guard.host_of(url), "too many redirects")


class World:
    """What a check may touch, for one errand."""

    def __init__(self, owner):
        self.owner = owner
        self.now = store.now()
        self.approved = store.approved_sites(owner)

    def fetch(self, url):
        return fetch(url, self.approved)

    def forecast(self):
        lat, lon = where(self.owner)
        if WEATHER_URL:
            return configured_forecast(lat, lon)
        point = json.loads(fetch("%s/points/%.4f,%.4f" % (NWS, lat, lon), ()))
        url = point["properties"]["forecast"]
        return json.loads(fetch(url, ()))["properties"]["periods"]

    def events(self, start, end):
        return ha.events(start, end)


def configured_forecast(lat, lon):
    """The forecast periods from WEATHER_URL, which answers like
    api.weather.gov. Not through the guard, as the guard refuses in-cluster
    names; the forecast link must stay on WEATHER_URL instead."""
    point = json.loads(fetch_configured("%s/points/%.4f,%.4f"
                                        % (WEATHER_URL, lat, lon)))
    url = point["properties"]["forecast"]
    if not url.startswith(WEATHER_URL + "/"):
        raise RuntimeError("the forecast link leaves WEATHER_URL: %s" % url)
    return json.loads(fetch_configured(url))["properties"]["periods"]


def fetch_configured(url):
    """The text at an address from this pod's own settings. No redirects."""
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    # The address comes from WEATHER_URL, set by the operator, not a user.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with _opener.open(req, timeout=20) as response:
        return response.read(MAX_BYTES).decode("utf-8", "replace")


def where(owner):
    """(lat, lon) for this person's weather: the ZIP code they chose in the
    app, else the house that Home Assistant knows."""
    own = store.place(owner)
    if own:
        return own["lat"], own["lon"]
    return ha.location()


def place_key(owner):
    """The name of this person's weather place, for caches and told keys:
    their ZIP code, or "house"."""
    own = store.place(owner)
    return own["zip"] if own else "house"


def weather_now(owner):
    """weather.now() for this person's place, cached under that place."""
    return weather.now(World(owner).forecast, place=place_key(owner))


def weather_card(owner, city="", region="", day="today", days=1, show_town=True):
    """forecast.look() for this person: a named city, else their own place."""
    if WEATHER_URL:
        # A QA run has no internet, and its fake service has no hours.
        raise forecast.NoForecast("There is no forecast service here.")
    return forecast.look(
        # Short: the quick door must answer before the app gives up on it.
        lambda url: fetch(url, forecast.HOSTS, timeout=4),
        lambda: where(owner), city, region, day, days, show_town=show_town)


def household_facts():
    """One string per shared household memory, from the read-only server."""
    return _reader_lines("list_memories")


def personal_facts(owner):
    """One string per memory that belongs to `owner` alone.

    Asked of the FULL memory server, as that owner: the same shared secret and
    owner header the chat backend sends. The server marks a personal fact with
    its owner's key in brackets; a household fact has no mark, and is skipped
    here because every owner already gets those.
    """
    secret = os.environ.get("MCP_TRUSTED_SECRET", "")
    if not MEMORY_URL or not secret:
        return []
    lines = _mcp_lines(MEMORY_URL, "list_memories", {
        "X-MCP-Secret": secret, "X-User-Email": owner})
    mark = " (%s):" % owner
    return [ln.split(mark, 1)[1].strip() for ln in lines if mark in ln]


def _reader_lines(tool):
    """Lines from memory-mcp's reader, with its secret when one is set."""
    reader_secret = os.environ.get("MCP_READER_SECRET", "")
    headers = {}
    if reader_secret:
        headers["X-MCP-Secret"] = reader_secret
    return _mcp_lines(READER_URL, tool, headers)


def _mcp_lines(url, tool, extra, args=None):
    if not url:
        return []
    hdr = dict({"Content-Type": "application/json",
                "Accept": "application/json, text/event-stream"}, **extra)

    def rpc(body, sid=None):
        h = dict(hdr)
        if sid:
            h["Mcp-Session-Id"] = sid
        # The URL is one of the fixed MCP endpoints from config, not user input.
        # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
        r = urllib.request.urlopen(urllib.request.Request(
            url, data=json.dumps(body).encode(), headers=h), timeout=20)
        raw = r.read().decode("utf-8", "replace")
        data = [ln[5:] for ln in raw.splitlines() if ln.startswith("data:")]
        try:
            return r.headers.get("Mcp-Session-Id"), json.loads(data[-1] if data else raw)
        except ValueError:
            return r.headers.get("Mcp-Session-Id"), {}

    sid, _ = rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-03-26", "capabilities": {},
        "clientInfo": {"name": "errand-runner", "version": "1"}}})
    try:
        rpc({"jsonrpc": "2.0", "method": "notifications/initialized"}, sid)
    except (OSError, ValueError):
        pass
    _, res = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
        "name": tool, "arguments": args or {}}}, sid)
    text = "".join(c.get("text", "") for c in
                   (res.get("result") or {}).get("content", []))
    return [ln.strip(" -*") for ln in text.splitlines() if ln.strip(" -*")]


def run_one(e):
    """Take one look. Returns what happened, for the log and the tests."""
    t = store.now()
    until = dt.datetime.fromisoformat(e["until"])
    if e["kind"] != "remind" and t > until:
        store.set_state(e["id"], store.EXPIRED)
        store.log(e["owner"], "expired", "", e["id"])
        return "expired"
    nxt = t + dt.timedelta(minutes=max(e["every"], 1))
    try:
        message, memo = checks.RUN[e["kind"]](e, World(e["owner"]))
    except Blocked as b:
        if b.verdict == guard.ASK:
            store.set_state(e["id"], store.WAITING)
            store.ask(e["owner"], e["id"], b.host,
                      "May Kevin read %s for you?" % b.host)
            store.log(e["owner"], "asked", "May I read %s?" % b.host, e["id"])
            return "asked"
        store.set_state(e["id"], store.REFUSED)
        store.log(e["owner"], "refused", "%s: %s" % (b.host, b), e["id"])
        return "refused"
    except Exception as x:  # noqa: BLE001 -- a broken site must not stop the rest
        store.ran(e["id"], "error: %s" % str(x)[:120], e["memo"], nxt)
        store.log(e["owner"], "look-failed", str(x)[:200], e["id"])
        return "error"
    done = e["kind"] == "remind"
    store.ran(e["id"], "fired" if message else "nothing new", memo, nxt,
              store.DONE if done else None)
    if message:
        said = message if not e["note"] or done else "%s (%s)" % (message, e["note"])
        store.log(e["owner"], "fired", said, e["id"])
        return "fired"
    return "nothing"


def loop():
    store.init()
    last_beat = 0.0
    while True:
        try:
            for e in store.due():
                run_one(e)
            import nudges                      # late: it imports this module
            now = store.now()
            ready = nudges.planned_ready(now, OWNERS) if OWNERS else []
            if ready:
                # Each person's planned pass, also late when their own quiet
                # hours held it back.
                sent = nudges.run(ready, now)
                nudges.mark_planned(ready, now)
                store.log("system", "nudge-pass", "%d nudges" % sent)
            elif OWNERS and nudges.adhoc_due(store.now(),
                                             store.last_of("nudge-adhoc"),
                                             OWNERS):
                store.log("system", "nudge-adhoc", "%d nudges"
                          % nudges.run(OWNERS, adhoc=True))
            push.deliver()
            if time.time() - last_beat > 300:
                store.log("system", "worker-beat")
                last_beat = time.time()
        except Exception:  # noqa: BLE001 -- the loop must outlive any one bug
            traceback.print_exc()
        time.sleep(60)
