"""effort -- decides if the chat model should think before it answers.

Thinking makes Kevin better at sums and plans, but it is most of the wait for
an easy question. Before the app asks the chat model, it asks here first
(POST /api/effort), and picks the chat entry that thinks or the one that does
not.

The chat model itself decides, with one word and without thinking. It must be
the SAME model as the chat's: another one, or another context size, could push
the chat model off the graphics card. EFFORT_MODEL empty (the default) turns
this off. Off, slow, unsure or broken all mean "think", as before.
"""
import json
import os
import urllib.request

MODEL = os.environ.get("EFFORT_MODEL", "")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://ollama:11434").rstrip("/")
WAIT = 3                 # seconds; after that Kevin thinks
MAX_LETTERS = 600        # a longer ask is not an easy one
EASY = "easy"

INSTRUCTIONS = """You sort requests for a home assistant. Do not answer the
request. Reply with one word: EASY or HARD.

EASY: a good answer comes at once. Small talk, a joke, a well known fact, the
meaning of a word, one simple how-to, the weather, the news, or one action or
lookup (a list, the calendar, a light, a message, a reminder).

HARD: a good answer needs steps worked out first. Any sum, or a question about
amounts, prices, times or dates that must be calculated. A puzzle. A plan or a
schedule. Comparing choices or giving advice that weighs several things.
Writing or fixing code. Several requests in one. Anything where the person
asks you to think, check or be careful.

If you are not sure, reply HARD."""

EXAMPLES = [
    ("who painted the mona lisa", "EASY"),
    ("add eggs and butter to the shopping list", "EASY"),
    ("what is 15 percent of 86", "HARD"),
    ("do I have anything on friday", "EASY"),
    ("which of these two phones should I buy", "HARD"),
    ("why is the sky blue", "EASY"),
    ("plan dinners for the week with what we have", "HARD"),
    ("and what about the other one", "HARD"),
]


def enabled():
    """True when a model is set to decide."""
    return bool(MODEL)


def messages(text):
    """The chat for the model: instructions, examples, then the ask."""
    chat = [{"role": "system", "content": INSTRUCTIONS}]
    for ask, word in EXAMPLES:
        chat.append({"role": "user", "content": ask})
        chat.append({"role": "assistant", "content": word})
    chat.append({"role": "user", "content": text})
    return chat


def ask_model(text):
    """The model's raw answer about `text`. Raises OSError or ValueError on
    any trouble."""
    body = {
        "model": MODEL,
        "stream": False,
        "think": False,
        "messages": messages(text),
        # No num_ctx here: another context size would load the model again.
        "options": {"temperature": 0, "num_predict": 4},
    }
    req = urllib.request.Request(OLLAMA_URL + "/api/chat",
                                 data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    # The URL is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(req, timeout=WAIT) as response:
        return json.load(response)["message"]["content"]


def should_think(text):
    """False only when the model says that `text` is an easy ask."""
    if not enabled():
        return True
    if not isinstance(text, str):
        return True
    ask = text.strip()
    if not ask or len(ask) > MAX_LETTERS:
        return True
    try:
        said = ask_model(ask)
    except (OSError, ValueError, KeyError, TypeError):
        return True
    if not isinstance(said, str):
        return True
    return said.strip(" .\n").lower() != EASY
