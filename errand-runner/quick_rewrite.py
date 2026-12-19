"""quick_rewrite -- a small model rewrites a house command that Home
Assistant's own matcher did not understand into one plain sentence it does
("make the living room bright" -> "turn on the living room lights").

The small model never acts. It only writes a sentence, and quick.py gives
that sentence to the same built-in matcher, behind the same fence. When the
model is off, slow, unsure or says anything odd, the ask goes to the chat
model as before. QUICK_MODEL empty (the default) turns this off.
"""
import json
import os
import urllib.request

MODEL = os.environ.get("QUICK_MODEL", "")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
WAIT = 4                 # seconds; after that the chat model gets the ask
NOT_A_COMMAND = "none"

INSTRUCTIONS = """You rewrite one spoken request for a smart home into one
plain command that Home Assistant understands. Use one of these forms:
- turn on the <device>
- turn off the <device>
- turn on the <area> lights
- turn off the <area> lights
- set the <device> to <number> percent
- set the <area> lights to <number> percent
- is the <device> on
Keep the person's own names for rooms and devices. Never add a room or a
device they did not say. If the request is anything else (a question, a
lock, a door, a timer, something for later, or more than one command),
answer NONE. Answer with the command only, in lower case."""

EXAMPLES = [
    ("can you switch the living room lights on", "turn on the living room lights"),
    ("make the kitchen brighter", "set the kitchen lights to 100 percent"),
    ("kill the tv", "turn off the tv"),
    ("dim the bedroom lights to half", "set the bedroom lights to 50 percent"),
    ("unlock the front door", "NONE"),
    ("whats the capital of france", "NONE"),
]


def enabled():
    """True when a small model is set."""
    return bool(MODEL)


def messages(text):
    """The chat for the model: instructions, examples, then the ask."""
    chat = [{"role": "system", "content": INSTRUCTIONS}]
    for ask, command in EXAMPLES:
        chat.append({"role": "user", "content": ask})
        chat.append({"role": "assistant", "content": command})
    chat.append({"role": "user", "content": text})
    return chat


def ask_model(text):
    """The small model's raw answer to `text`. Raises OSError or ValueError
    on any trouble."""
    body = {
        "model": MODEL,
        "stream": False,
        "think": False,
        "keep_alive": -1,
        "messages": messages(text),
        "options": {"temperature": 0, "num_predict": 24, "num_ctx": 1024},
    }
    req = urllib.request.Request(OLLAMA_URL + "/api/chat",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    # The URL is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(req, timeout=WAIT) as response:
        return json.load(response)["message"]["content"]


def rewrite(text):
    """The plain command for `text`, as the model wrote it, or None when the
    model is off, fails, or says it is not a command."""
    if not enabled():
        return None
    try:
        said = ask_model(text)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(said, str):
        return None
    lines = said.strip().splitlines()
    if not lines:
        return None
    command = lines[0].strip().lower()
    if command.strip(" .") == NOT_A_COMMAND:
        return None
    return command
