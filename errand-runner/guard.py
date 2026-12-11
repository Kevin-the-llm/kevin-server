"""guard.py -- one function decides whether an errand may touch something.

    decide(action) -> ("allow" | "deny" | "ask", reason)

No model is involved. The chat model can ask for an errand; it can never
answer this question. An "ask" is shown to a person in the app, on a screen
the model cannot write to.

Actions are plain dicts:

    {"type": "fetch", "url": "https://...", "owner": "alex"}
    {"type": "write", "target": "todo" | "calendar" | "reminder"}

Rules, in order:

  fetch
    deny   not http/https, a bare IP address, a non-standard port, or a name
           on the home network (.local, .lan, no dot);
    ask    a host that is neither built in nor approved by this owner: a
           person approves it once, in the app. It is not looked up first;
    deny   a built-in or approved host that resolves to a private, loopback
           or link-local address -- the home network is never a target;
    allow  a host on the built-in list (the weather service);
    allow  a host this owner approved before.
  write
    allow  the three fenced targets. Each one can be undone and none leaves
           the house: the assistant's own to-do list, its own calendar, and a
           reminder to the person who asked.
  anything else
    deny   what is not on the list is not allowed.
"""
import ipaddress
import socket
import urllib.parse

ALLOW, DENY, ASK = "allow", "deny", "ask"

# Hosts every owner may use without asking. Fixed services the errand code
# itself calls, never user input.
BUILTIN_HOSTS = frozenset({"api.weather.gov"})
WRITE_TARGETS = frozenset({"todo", "calendar", "reminder"})
PORTS = {"http": 80, "https": 443}
# IPv6 ranges that carry or stand for an inner address Python does not look
# at: NAT64, 6to4 and the old site-local range.
INNER_ADDRESS_NETWORKS = (ipaddress.ip_network("64:ff9b::/96"),
                          ipaddress.ip_network("2002::/16"),
                          ipaddress.ip_network("fec0::/10"))


def _resolve(host):
    """Every address `host` resolves to. Separate so tests can replace it."""
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return sorted({i[4][0] for i in infos})


def is_public(addr):
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.version == 6:
        for network in INNER_ADDRESS_NETWORKS:
            if ip in network:
                return False
    return ip.is_global and not ip.is_multicast


def looks_like_a_number(label):
    """True for "1", "010" or "0x7f": no real top-level name is a number,
    but 0x7f.1 is another way to write 127.0.0.1."""
    if label.isdigit():
        return True
    return label.startswith("0x")


def host_of(url):
    """Lower-case host of an http(s) URL, or None if the URL is not usable."""
    try:
        u = urllib.parse.urlsplit(url.strip())
        host = (u.hostname or "").lower().rstrip(".")
        port = u.port
    except (ValueError, AttributeError):
        return None
    if u.scheme not in PORTS or not host or u.username or u.password:
        return None
    if port is not None and port != PORTS[u.scheme]:
        return None
    return host


def decide(action, approved=frozenset(), resolve=_resolve):
    kind = (action or {}).get("type")
    if kind == "write":
        if action.get("target") in WRITE_TARGETS:
            return ALLOW, "a fenced target that can be undone"
        return DENY, "not a target the assistant may write to"
    if kind != "fetch":
        return DENY, "not an action the guard knows"

    host = host_of(str(action.get("url", "")))
    if host is None:
        return DENY, "not a plain http(s) address on the standard port"
    try:
        ipaddress.ip_address(host)
        return DENY, "an address by number, not by name"
    except ValueError:
        pass
    if looks_like_a_number(host.rsplit(".", 1)[-1]):
        return DENY, "an address by number, not by name"
    if "." not in host or host.endswith((".local", ".home", ".lan",
                                         ".internal", ".localhost")):
        return DENY, "a name on the home network"
    # A new name is never looked up: a lookup alone can carry words out of
    # the house (secret.attacker.example), before any person said yes.
    if host not in BUILTIN_HOSTS and host not in approved:
        return ASK, "a new site: a person must approve it once"
    try:
        addrs = resolve(host)
    except OSError:
        return DENY, "the name does not resolve"
    if not addrs or not all(is_public(a) for a in addrs):
        return DENY, "the name points into a private network"
    if host in BUILTIN_HOSTS:
        return ALLOW, "a built-in service"
    return ALLOW, "approved before"
