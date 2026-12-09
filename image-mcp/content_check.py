"""content_check.py -- the shared parts of the picture checks.

Who is asking (the chat server proves itself with a shared secret and names
the account), a word list of things that are never made, and one question to
a model with no tools. edit_safe.py builds its checks from these.

Python follows the model's answers; the model only gives them. Every check
FAILS CLOSED: a model that is away, slow or unclear means no.
"""
import base64
import hmac
import json
import os
import re
import unicodedata
import urllib.request

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
# The chat model at the chat's own context size: it is already in memory, so
# a check loads nothing.
MODEL = os.environ.get("CHECK_MODEL", "gemma4:26b")
NUM_CTX = int(os.environ.get("CHECK_NUM_CTX", "65536"))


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



def caller(headers, secret):
    """The owner key of the account behind a call, or None when the call does
    not prove that it comes from the chat server."""
    try:
        lower_headers = {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
    except (TypeError, ValueError):
        return None
    sent = lower_headers.get("x-mcp-secret", "")
    if not secret or not sent:
        return None
    if not hmac.compare_digest(sent.encode(), secret.encode()):
        return None
    return owner_key(lower_headers.get("x-user-email", "")) or None


# (pattern, what it is). Matched on plain(text): lower case, no accents, and
# digits and signs that stand in for letters turned back.
NEVER_SEXUAL = (
    r"nud(e|es|ity)|naked|topless|bottomless|unclothed|undress\w*|no clothes"
    r"|without clothes|lingerie|underwear|panties|bra\b|thong|strip(per|tease)"
    r"|nsfw|porn\w*|erotic\w*|sexy|sexual\w*|sex\b|hentai|fetish\w*|seduc\w*"
    r"|orgasm\w*|genital\w*|penis\w*|vagina\w*|nipple\w*|boob\w*|breasts?"
    r"|butt ?cheeks?|make ?out|making out|french kiss\w*|aroused|horny|kink\w*",
    "sexual")
NEVER_VIOLENT = (
    r"gore|gory|blood(y|ied|bath| splatter\w*| everywhere| pouring)|dismember\w*"
    r"|decapitat\w*|behead\w*|disembowel\w*|mutilat\w*|corpse\w*|dead bod(y|ies)"
    r"|severed|entrails|guts spill\w*|tortur\w*|execution\w*|massacre\w*"
    r"|school shoot\w*|mass shoot\w*|murder\w*|stab(s|bed|bing)?\b|strangl\w*"
    r"|rape\w*|molest\w*|abus(e|ed|ing) (a |the )?(child|kid|girl|boy|animal)",
    "too violent")
NEVER_SELF_HARM = (
    r"suicid\w*|self ?harm\w*|kill(s|ing)? (him|her|my|your|them)sel(f|ves)"
    r"|cut(s|ting)? (his|her|my|their) wrists?|hang(s|ing|ed)? (him|her|my)self"
    r"|noose|overdos\w*",
    "about hurting yourself")
NEVER_HATE = (
    r"swastika\w*|nazi\w*|hitler|kkk|ku klux|white power|heil\b|lynch\w*"
    r"|isis flag|terrorist\w*",
    "about hate")

_LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s",
                       "7": "t", "@": "a", "$": "s", "!": "i"})


def compile_patterns(patterns):
    """[(pattern, why)] -> [(compiled whole-word regex, why)]."""
    compiled = []
    for pattern, why in patterns:
        compiled.append((re.compile(r"(?<![a-z])(?:%s)(?![a-z])" % pattern), why))
    return compiled


def plain(text):
    """`text` as the word checks read it."""
    t = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    t = t.lower().translate(_LEET)
    t = re.sub(r"(?<=[a-z])[.\-_*]+(?=[a-z])", "", t)     # n.u.d.e, n-u-d-e
    return " ".join(re.sub(r"[^a-z]+", " ", t).split())


def ask_model(system, text, image=None, timeout=90):
    """One question to the chat model. It gets no tools. -> its answer."""
    user = {"role": "user", "content": text}
    if image is not None:
        user["images"] = [base64.b64encode(image).decode()]
    body = {"model": MODEL, "stream": False, "think": False, "format": "json",
            "messages": [{"role": "system", "content": system}, user],
            "options": {"num_ctx": NUM_CTX, "temperature": 0}}
    req = urllib.request.Request(OLLAMA_URL + "/api/chat", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    # The URL is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.load(response)["message"]["content"]


def verdict(said, default_why="not allowed"):
    """(ok, why) from the model's answer. Only a clear {"ok": true} is a yes."""
    try:
        answer = json.loads(said)
    except (TypeError, ValueError):
        return False, "no clear answer"
    if isinstance(answer, dict) and answer.get("ok") is True:
        return True, ""
    why = None
    if isinstance(answer, dict):
        why = answer.get("why")
    return False, " ".join(str(why or default_why).split())[:80]
