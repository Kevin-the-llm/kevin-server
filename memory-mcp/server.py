#!/usr/bin/env python3
"""
memory-mcp -- gives Kevin a persistent, hand-editable memory.

It exposes save/update/delete/list tools that the chat model calls, and it
stores each fact as a human-readable markdown file with a small front matter
block, one fact per file, plus a MEMORY.md index for humans. The files can be
opened, grepped, hand-edited and backed up as plain text.

Streamable HTTP on :9400. It never calls a model or anything outside the pod.

WHOSE FACT IS THIS? Every memory carries an `owner`. HOUSEHOLD is the shared
pool everyone sees; anything else is one person's own and is shown only to
them. The chat server says who is asking (see "who is asking" below), so the
model can only choose between "mine" and "household".

WHOSE WORDS ARE THESE? A fact Kevin found on his own, or one from what other
people wrote (a text, an email), is waiting until its owner says yes. The chat model never sees a waiting fact.
The doors for that (/memories) are for Kevin's other services, not the model.
"""
import hmac
import json
import os
import re
import secrets
import tempfile
import time

from mcp.server.mcpserver import Context, MCPServer

MEMORY_DIR = os.environ.get("MEMORY_DIR", "/data/memory")
HOST = os.environ.get("MCP_HTTP_HOST", "127.0.0.1")
PORT = int(os.environ.get("MCP_HTTP_PORT", "9400"))
INDEX = "MEMORY.md"

# Unknown types fold to "reference".
TYPES = ("user", "household", "project", "reference")
HOUSEHOLD = "household"

# A waiting fact is not used until its owner says yes.
SAVED, WAITING = "saved", "waiting"
# Who wrote the words a fact comes from: its owner, or somebody else.
PERSON, OTHERS = "person", "others"
MAX_FACT = 2000         # characters in a fact that a service adds or changes


def _person_key(email: str) -> str:
    """A person's key: the whole email address, lower case. Anything that is
    not one address folds to the shared pool, never to a made-up person."""
    address = (email or "").strip().lower()
    local, at_sign, domain = address.partition("@")
    if not local or not at_sign or not domain or "@" in domain:
        return HOUSEHOLD
    if len(address) > 254 or any(character.isspace() for character in address):
        return HOUSEHOLD
    return address


def _old_person_key(email: str) -> str:
    """The key used before 0.3.0: the part before the @ as a slug. Only for
    moving old files to the new key."""
    local = (email or "").split("@")[0]
    return re.sub(r"[^a-z0-9]+", "-", local.strip().lower()).strip("-")[:64]


def _stored_owner(text: str) -> str:
    """The owner written in a memory file. Empty means the shared pool. An
    old key with no @ is kept as it is: no account matches it until it is
    moved (MEMORY_MOVE_OWNERS)."""
    return (text or "").strip().lower() or HOUSEHOLD


mcp = MCPServer("memory")

# MCP_READER=1 starts a second, weaker copy of this server for callers that
# cannot say who they are, such as a voice assistant that a guest can speak to.
# In reader mode nothing can save, change or delete a memory, and
# list_memories returns the shared household facts only, whatever the caller
# sends. save_memory is offered as a stub that says it cannot save: without
# it, a model tells the speaker "OK, I've remembered that" and saves nothing.
READER = os.environ.get("MCP_READER", "") == "1"
# Optional. When set, the reader answers only callers that send it in the
# X-MCP-Secret header. Unset, the reader trusts the network: never publish it.
READER_SECRET = os.environ.get("MCP_READER_SECRET", "")
NO_VOICE_SAVE = ("Not saved. Memories cannot be saved by voice, because voice "
                 "does not know who is speaking. Tell the user exactly that, "
                 "and that they can save it in the chat app instead.")
# A spoken question rarely says "memory", so the voice model is told when to look.
READER_DESC = {
    "list_memories": (
        "Facts this household asked the assistant to remember: codes, "
        "colours, routines, preferences, where things are, who likes what. "
        "Call this FIRST for any question about the home or the household that "
        "you cannot answer from the device states. Read-only."),
    "save_memory": (
        "Call this when the user asks you to remember, save or note "
        "something. It tells you whether it was saved. Never say something "
        "was remembered without calling this and reading its answer."),
}

# A tool's description is the text the model reads when deciding whether and
# how to call it. Tuned wording can be mounted as a JSON file; without it the
# docstrings below are used and the tools still work.
TOOL_DESC_FILE = os.environ.get("TOOL_DESC_FILE", "/prompts/memory-mcp-tools.json")
try:
    with open(TOOL_DESC_FILE, encoding="utf-8") as _desc_file:
        _TOOL_DESC = json.load(_desc_file)
except (OSError, ValueError):
    _TOOL_DESC = {}


def _desc(name: str):
    """Tuned description for `name`, or None to fall back to the docstring."""
    return _TOOL_DESC.get(name) or None


def _writer_tool(name):
    """@mcp.tool for a tool that changes memories; not offered in reader mode."""
    if READER:
        return lambda function: function
    return mcp.tool(description=_desc(name))


if READER:
    @mcp.tool(name="save_memory", description=READER_DESC["save_memory"])
    def refuse_save(content: str = "") -> str:
        """The reader's stand-in for save_memory: it never saves."""
        return NO_VOICE_SAVE

# Who is asking. An MCP tool call carries no user identity, so the chat server
# sends two headers, and both must be right:
#
#   X-MCP-Secret   a shared secret (MCP_TRUSTED_SECRET). Proves the caller is
#                  the chat server.
#   X-User-Email   the logged-in account. The whole address is the owner key.
#
# A caller without the right secret is refused. A missing or empty email
# FAILS CLOSED to the shared pool.
TRUSTED_SECRET = os.environ.get("MCP_TRUSTED_SECRET", "")
SECRET_HEADER = "x-mcp-secret"
USER_HEADER = "x-user-email"
REFUSED = "Not allowed: this caller did not prove who it is."


class Refused(Exception):
    """The caller did not prove it is the chat server."""


def _caller(headers) -> str:
    """Owner key of the proven caller. Raises Refused otherwise, also when
    this server has no secret configured, so an unset variable can never turn
    "any secret" into "trusted"."""
    try:
        lower_headers = {str(k).lower(): str(v) for k, v in dict(headers or {}).items()}
    except (TypeError, ValueError):
        lower_headers = {}
    sent = lower_headers.get(SECRET_HEADER)
    if sent is None or not TRUSTED_SECRET:
        raise Refused()
    if not hmac.compare_digest(sent.encode(), TRUSTED_SECRET.encode()):
        raise Refused()
    return _person_key(lower_headers.get(USER_HEADER, ""))


def _who(ctx) -> str:
    """_caller() for a tool's Context. No context, or no HTTP request behind
    it, is refused."""
    if ctx is None:
        raise Refused()
    try:
        headers = ctx.headers
    except Exception:  # noqa: BLE001 -- no HTTP request behind this call
        raise Refused()
    return _caller(headers)


def _reader_may_ask(ctx) -> bool:
    """In reader mode: True when no reader secret is set, or the caller sent it."""
    if not READER_SECRET:
        return True
    try:
        lower_headers = {str(k).lower(): str(v) for k, v in dict(ctx.headers or {}).items()}
    except Exception:  # noqa: BLE001 -- no HTTP request behind this call
        return False
    sent = lower_headers.get(SECRET_HEADER, "")
    return hmac.compare_digest(sent.encode(), READER_SECRET.encode())


def _mine(memory: dict, caller: str) -> bool:
    """May the chat model see or change this memory for `caller`?"""
    if memory["state"] != SAVED:
        return False
    return memory["owner"] in (HOUSEHOLD, caller)


def _owners_from(text: str) -> frozenset:
    """The people in a comma-separated list of email addresses."""
    owners = set()
    for email in (text or "").split(","):
        key = _person_key(email)
        if key != HOUSEHOLD:
            owners.add(key)
    return frozenset(owners)


# Shared facts reach every person's chat and the owners' phones, so only the
# people listed here may save, change or delete one. Empty: nobody may.
OWNERS = _owners_from(os.environ.get("MEMORY_OWNERS", ""))
OWNERS_ONLY = ("Not done. Only an owner of this home can save or change a "
               "memory the whole household sees. Tell the user exactly that, "
               "and that they can still save it as their own.")


def _may_share(caller: str) -> bool:
    """May `caller` save, change or delete a shared household fact?"""
    return caller in OWNERS


def _may_change(memory: dict, caller: str) -> bool:
    """May `caller` change or delete this memory they can see?"""
    if memory["owner"] == HOUSEHOLD:
        return _may_share(caller)
    return memory["owner"] == caller


def _owner_for(requested: str, caller: str) -> str:
    """The owner a new or changed fact gets: "household" stays shared, and
    anything else means the caller's own, whatever name the model wrote."""
    if _stored_owner(requested) == HOUSEHOLD:
        return HOUSEHOLD
    return caller


def _slug(text: str) -> str:
    """A file name for a memory: kebab-case, at most 64 characters."""
    slug = re.sub(r"[^a-z0-9]+", "-", (text or "").strip().lower()).strip("-")
    return slug[:64] or f"memory-{int(time.time())}"


def _norm_type(memory_type: str) -> str:
    """One of TYPES; anything else is "reference"."""
    memory_type = (memory_type or "").strip().lower()
    if memory_type in TYPES:
        return memory_type
    return "reference"


def _path(slug: str) -> str:
    """Where the memory named `slug` lives."""
    return os.path.join(MEMORY_DIR, f"{slug}.md")


def _write_atomic(path: str, text: str) -> None:
    """Write via temp+rename so a reader never sees a half-written file."""
    # The temp file sits beside its target: os.replace is only atomic within
    # one filesystem.
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as tmp_file:
            tmp_file.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _parse(path: str) -> dict | None:
    """Parse a memory file into a dict with the keys returned below. A minimal front matter parser (no PyYAML) matching what _render writes."""
    try:
        with open(path) as memory_file:
            raw = memory_file.read()
    except OSError:
        return None
    meta, body = {}, raw
    if raw.startswith("---"):
        end = raw.find("\n---", 3)
        if end != -1:
            for line in raw[3:end].strip().splitlines():
                if ":" in line:
                    key, _, value = line.partition(":")
                    meta[key.strip()] = value.strip()
            body = raw[end + 4:].lstrip("\n")
    return {
        "name": meta.get("name") or os.path.splitext(os.path.basename(path))[0],
        "description": meta.get("description", ""),
        "type": _norm_type(meta.get("type", "")),
        # A hand-written file with no `owner:` line is a shared fact.
        "owner": _stored_owner(meta.get("owner", "")),
        "source": meta.get("source", ""),
        "written_by": meta.get("written_by") or PERSON,
        "state": _stored_state(meta.get("state", "")),
        "content": body.strip(),
    }


def _stored_state(text: str) -> str:
    """The state in a memory file. Files from before 0.3.18 have none and are
    saved. A word that is not known counts as waiting, so it is never used."""
    if text in ("", SAVED):
        return SAVED
    return WAITING


def _render(name: str, description: str, memory_type: str, content: str,
            owner: str = HOUSEHOLD, source: str = "",
            written_by: str = PERSON, state: str = SAVED) -> str:
    """The text of a memory file."""
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {description}\n"
        f"type: {memory_type}\n"
        f"owner: {owner}\n"
        f"source: {source}\n"
        f"written_by: {written_by}\n"
        f"state: {state}\n"
        "---\n\n"
        f"{content.strip()}\n"
    )


def _all() -> list[dict]:
    """Every saved memory, sorted by file name. Waiting ones are left out, so
    nothing the model reads can hold one by mistake."""
    return [memory for memory in _with_waiting() if memory["state"] == SAVED]


def _with_waiting() -> list[dict]:
    """Every memory on disk, saved and waiting, sorted by file name."""
    if not os.path.isdir(MEMORY_DIR):
        return []
    memories = []
    for file_name in sorted(os.listdir(MEMORY_DIR)):
        if not file_name.endswith(".md") or file_name == INDEX:
            continue
        memory = _parse(os.path.join(MEMORY_DIR, file_name))
        if memory:
            memories.append(memory)
    return memories


def _visible_to(memories: list[dict], owner: str) -> list[dict]:
    """The shared pool, plus `owner`'s own facts. With no owner: the shared
    pool ONLY, never everything."""
    who = HOUSEHOLD
    if owner:
        who = owner
    visible = []
    for memory in memories:
        if memory["owner"] in (HOUSEHOLD, who):
            visible.append(memory)
    return visible


def _rebuild_index() -> None:
    """Maintain MEMORY.md, a human-browsable index with one line per fact."""
    memories = _all()
    lines = ["# MEMORY", "",
             "Kevin's persistent memory. One fact per file; this index is",
             "written by memory-mcp. Files are plain markdown: hand-edit freely.",
             ""]
    for memory_type in TYPES:
        group = [memory for memory in memories if memory["type"] == memory_type]
        if not group:
            continue
        lines.append(f"## {memory_type}")
        for memory in group:
            description = memory["description"] or memory["content"][:80]
            # Only personal facts are tagged: "(household)" on every shared
            # fact would be noise.
            who = ""
            if memory["owner"] != HOUSEHOLD:
                who = f" _({memory['owner']})_"
            lines.append(f"- [{memory['name']}]({memory['name']}.md){who} — {description}")
        lines.append("")
    _write_atomic(os.path.join(MEMORY_DIR, INDEX), "\n".join(lines).rstrip() + "\n")


@_writer_tool("save_memory")
def save_memory(content: str, type: str = "user",
                name: str = "", description: str = "",
                owner: str = HOUSEHOLD, ctx: Context = None) -> str:
    """Save a long-term memory about the user.

    Args:
      content: the fact, as a short clear statement.
      type: one of "user", "household", "project", "reference".
      name: OPTIONAL kebab-case id; derived from the content if omitted.
            Reusing an existing name updates that memory.
      description: OPTIONAL one-line summary; the content is used if omitted.
      owner: "household" (everyone in the house sees it, the default; only
             an owner of the home may save one) or "me" for a fact that is
             only about the person you talk to.
    """
    try:
        caller = _who(ctx)
    except Refused:
        return REFUSED
    content = (content or "").strip()
    if not content:
        return "Nothing to save: content was empty."
    memory_type = _norm_type(type)
    slug = _slug(name or content)
    summary = (description or content).strip().splitlines()[0][:200]
    who = _owner_for(owner, caller)
    if who == HOUSEHOLD and not _may_share(caller):
        return OWNERS_ONLY
    existing = _parse(_path(slug))
    source, written_by = "chat", PERSON
    if existing:
        # The model cannot overwrite someone else's fact, a shared one the
        # caller may not change, or a waiting one, by reusing its name.
        if not _mine(existing, caller) or not _may_change(existing, caller):
            return f"The name '{slug}' is already in use. Choose another name."
        # Somebody else's words stay marked as theirs.
        if existing["written_by"] == OTHERS:
            source, written_by = existing["source"], OTHERS
    _write_atomic(_path(slug), _render(slug, summary, memory_type, content, who,
                                       source, written_by))
    _rebuild_index()
    return f"Saved memory '{slug}' ({memory_type}, owner: {who})."


@mcp.tool(description=READER_DESC["list_memories"] if READER
          else _desc("list_memories"))
def list_memories(ctx: Context = None) -> str:
    """List the long-term memories of the person you talk to and of the
    household, grouped by type."""
    if READER:
        if not _reader_may_ask(ctx):
            return REFUSED
        memories = [memory for memory in _all() if memory["owner"] == HOUSEHOLD]
    else:
        try:
            caller = _who(ctx)
        except Refused:
            return REFUSED
        memories = _visible_to(_all(), caller)
    if not memories:
        return "No memories saved yet."
    lines = []
    for memory_type in TYPES:
        group = [memory for memory in memories if memory["type"] == memory_type]
        if not group:
            continue
        lines.append(f"[{memory_type}]")
        for memory in group:
            who = ""
            if memory["owner"] != HOUSEHOLD:
                who = f" ({memory['owner']})"
            if memory["written_by"] == OTHERS:
                who += f" (from {memory['source']}, somebody else's words)"
            lines.append(f"  - {memory['name']}{who}: {memory['content']}")
    return "\n".join(lines)


@_writer_tool("update_memory")
def update_memory(name: str, content: str = "", description: str = "",
                  type: str = "", owner: str = "", ctx: Context = None) -> str:
    """Update an existing memory by its `name`. Only the fields you pass are changed."""
    try:
        caller = _who(ctx)
    except Refused:
        return REFUSED
    slug = _slug(name)
    existing = _parse(_path(slug))
    # Someone else's memory answers exactly like a missing one.
    if not existing or not _mine(existing, caller):
        return f"No memory named '{slug}'. Use save_memory to create it."
    if not _may_change(existing, caller):
        return OWNERS_ONLY
    new_content = content.strip() or existing["content"]
    new_type = existing["type"]
    if type:
        new_type = _norm_type(type)
    new_owner = existing["owner"]
    if owner:
        new_owner = _owner_for(owner, caller)
    if new_owner == HOUSEHOLD and not _may_share(caller):
        return OWNERS_ONLY
    new_description = (description.strip() or existing["description"]
                       or new_content)
    # One line only: a second line could rewrite the file's header, owner included.
    new_description = new_description.strip().splitlines()[0][:200]
    _write_atomic(_path(slug),
                  _render(slug, new_description, new_type, new_content, new_owner,
                          existing["source"], existing["written_by"]))
    _rebuild_index()
    return f"Updated memory '{slug}'."


@_writer_tool("delete_memory")
def delete_memory(name: str, ctx: Context = None) -> str:
    """Delete a memory permanently by its `name`."""
    try:
        caller = _who(ctx)
    except Refused:
        return REFUSED
    slug = _slug(name)
    path = _path(slug)
    existing = None
    if os.path.exists(path):
        existing = _parse(path)
    if not existing or not _mine(existing, caller):
        return f"No memory named '{slug}'."
    if not _may_change(existing, caller):
        return OWNERS_ONLY
    os.remove(path)
    _rebuild_index()
    return f"Deleted memory '{slug}'."


class BadRequest(Exception):
    """A service sent something these doors do not take."""


def _checked_content(form) -> str:
    """The words of a fact in a service's request, on one line."""
    if not isinstance(form, dict):
        raise BadRequest("send a JSON object")
    content = form.get("content")
    if not isinstance(content, str) or not content.strip():
        raise BadRequest("'content' is missing")
    content = " ".join(content.split())
    if len(content) > MAX_FACT:
        raise BadRequest("'content' is over %d characters" % MAX_FACT)
    return content


def _checked_fact(form) -> dict:
    """The fact in a service's request, cleaned. Raises BadRequest."""
    content = _checked_content(form)
    source = form.get("source")
    if not isinstance(source, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,29}", source):
        raise BadRequest("'source' must be an app's short name, like email")
    written_by = form.get("written_by")
    if written_by not in (PERSON, OTHERS):
        raise BadRequest("'written_by' must be person or others")
    waits = form.get("waits", False)
    if not isinstance(waits, bool):
        raise BadRequest("'waits' must be true or false")
    # Somebody else's words always wait, whatever the service says.
    if written_by == OTHERS:
        waits = True
    return {"content": content, "source": source, "written_by": written_by,
            "waits": waits}


def add_fact(caller: str, form) -> dict:
    """Keep a fact that a service found for `caller`, always as their own. It
    can wait for the owner's yes."""
    fact = _checked_fact(form)
    state = SAVED
    if fact["waits"]:
        state = WAITING
    # The random end keeps it from landing on a memory that is already there.
    slug = "%s-%s" % (_slug(fact["content"])[:50].strip("-"), secrets.token_hex(4))
    _write_atomic(_path(slug), _render(slug, fact["content"][:200], "user",
                                       fact["content"], caller, fact["source"],
                                       fact["written_by"], state))
    _rebuild_index()
    return _for_app(_parse(_path(slug)), caller)


def _for_app(memory: dict, caller: str) -> dict:
    """A memory as the Kevin app shows it."""
    return {
        "name": memory["name"],
        "content": memory["content"],
        "source": memory["source"],
        "written_by": memory["written_by"],
        "state": memory["state"],
        "shared": memory["owner"] == HOUSEHOLD,
        "can_delete": _may_change(memory, caller),
    }


def facts_of(caller: str) -> list[dict]:
    """What `caller` may see, waiting facts included."""
    return [_for_app(memory, caller)
            for memory in _visible_to(_with_waiting(), caller)]


def _fact_named(name: str) -> dict | None:
    """The memory whose file is exactly `name`, or None."""
    if name != _slug(name):
        return None
    return _parse(_path(name))


def answer_fact(caller: str, name: str, keep: bool) -> bool:
    """The owner's yes or no to a waiting fact. False when `caller` has no
    waiting fact with that name."""
    memory = _fact_named(name)
    if not memory or memory["owner"] != caller or memory["state"] != WAITING:
        return False
    if keep:
        _write_atomic(_path(name), _render(name, memory["description"], memory["type"],
                                           memory["content"], caller, memory["source"],
                                           memory["written_by"], SAVED))
    else:
        os.remove(_path(name))
    _rebuild_index()
    return True


def change_fact(caller: str, name: str, form) -> bool:
    """Put the person's own words in a memory they may change. One that waited
    is saved: whoever writes it down again has said yes to it."""
    content = _checked_content(form)
    memory = _fact_named(name)
    if not memory or not _may_change(memory, caller):
        return False
    _write_atomic(_path(name), _render(name, content[:200], memory["type"], content,
                                       memory["owner"], "chat", PERSON, SAVED))
    _rebuild_index()
    return True


def remove_fact(caller: str, name: str) -> bool:
    """Delete a memory that `caller` may change, saved or waiting."""
    memory = _fact_named(name)
    if not memory or not _may_change(memory, caller):
        return False
    os.remove(_path(name))
    _rebuild_index()
    return True


def _service_caller(headers) -> str:
    """The person a service asks for. Unlike a chat tool, a request that names
    nobody is refused: there is no shared pool to fall back to."""
    caller = _caller(headers)
    if caller == HOUSEHOLD:
        raise Refused()
    return caller


async def _json_of(request):
    """The request's JSON body. Raises BadRequest."""
    try:
        return await request.json()
    except ValueError:
        raise BadRequest("the body is not JSON")


async def handle_facts(request) -> tuple[int, object]:
    """GET lists the person's facts; POST adds one."""
    try:
        caller = _service_caller(request.headers)
        if request.method == "GET":
            return 200, facts_of(caller)
        return 200, add_fact(caller, await _json_of(request))
    except Refused:
        return 401, {"error": REFUSED}
    except BadRequest as problem:
        return 400, {"error": str(problem)}


async def handle_one_fact(request) -> tuple[int, object]:
    """POST answers a waiting fact with {"keep": true or false}; PUT changes a
    fact to {"content": "..."}; DELETE removes one."""
    try:
        caller = _service_caller(request.headers)
        name = request.path_params["name"]
        if request.method == "DELETE":
            found = remove_fact(caller, name)
        elif request.method == "PUT":
            found = change_fact(caller, name, await _json_of(request))
        else:
            form = await _json_of(request)
            if not isinstance(form, dict) or not isinstance(form.get("keep"), bool):
                raise BadRequest('send {"keep": true or false}')
            found = answer_fact(caller, name, form["keep"])
    except Refused:
        return 401, {"error": REFUSED}
    except BadRequest as problem:
        return 400, {"error": str(problem)}
    if not found:
        return 404, {"error": "not found"}
    return 200, {"ok": True}


# The reader's callers cannot say who they are, so it has none of these doors.
if not READER:
    @mcp.custom_route("/memories", methods=["GET", "POST"])
    async def facts_door(request):
        from starlette.responses import JSONResponse
        status, body = await handle_facts(request)
        return JSONResponse(body, status_code=status)

    @mcp.custom_route("/memories/{name}", methods=["POST", "PUT", "DELETE"])
    async def one_fact_door(request):
        from starlette.responses import JSONResponse
        status, body = await handle_one_fact(request)
        return JSONResponse(body, status_code=status)


def move_old_owner_keys(emails: list[str]) -> int:
    """Give each listed person the files still under their old key (the part
    before the @). Returns how many files changed. Two listed people with
    the same old key cannot be told apart, so their files are left alone."""
    people_by_old_key: dict[str, list[str]] = {}
    for email in emails:
        new_key = _person_key(email)
        if new_key == HOUSEHOLD:
            continue
        old_key = _old_person_key(email)
        # "household@..." would otherwise take every shared fact for itself.
        if old_key == HOUSEHOLD:
            continue
        people_by_old_key.setdefault(old_key, []).append(new_key)
    moved = 0
    for memory in _all():
        new_keys = people_by_old_key.get(memory["owner"], [])
        if len(new_keys) != 1:
            continue
        slug = _slug(memory["name"])
        _write_atomic(_path(slug), _render(slug, memory["description"], memory["type"],
                                           memory["content"], new_keys[0],
                                           memory["source"], memory["written_by"]))
        moved += 1
    return moved


if __name__ == "__main__":
    if not READER:          # a reader mounts the store read-only
        os.makedirs(MEMORY_DIR, exist_ok=True)
        moved = move_old_owner_keys(os.environ.get("MEMORY_MOVE_OWNERS", "").split(","))
        if moved:
            print("moved %d memories to full-email owner keys" % moved, flush=True)
        _rebuild_index()
    # host/port are `run` kwargs in mcp 2.x, not constructor args. In a
    # container the default 127.0.0.1 means nothing outside the pod can reach
    # it, so the image sets MCP_HTTP_HOST.
    mcp.run(transport="streamable-http", host=HOST, port=PORT)
