"""quick.py -- easy asks that need no model: the weather, and the house.

The chat model takes about 15 seconds for "turn on the TV": it reads every
tool, picks one, then writes the answer. This file answers easy asks in
about a second, with no model at all.

  * The app sends the words here first (POST /api/quick).
  * The weather now: strict patterns below, answered from the forecast.
  * A timer or an alarm on the phone: plain sentences only (quick_clock.py).
  * Anything else goes to Home Assistant's OWN sentence matcher (its built-in
    Assist agent, no AI): "turn on the TV", "is the office light on", "add
    milk to the shopping list", "where is Ann". It only knows fixed sentence
    forms, so it either does the ask or says it did not understand.
  * When it did not understand, an optional small model may rewrite the ask
    into one plain sentence for that same matcher (quick_rewrite.py). The
    small model never acts itself.
  * Anything it does not understand, or does not fully do -- and any doubt --
    is "not mine" (None). The app then asks the chat model, exactly as
    before.

The fence for the house is Home Assistant's own: the built-in agent reaches
only what is exposed to Assist (Settings > Voice assistants > Expose). That is
the same set the chat's Home Assistant tools see, so nothing new opens up.
Adults only (server.py), like errands.
"""
import re
import time

import ha
import quick_clock
import quick_rewrite

# --- words ---------------------------------------------------------------------

_FILLER = re.compile(
    r"^(?:(?:hey|hi|ok|okay)\s+)?(?:kevin[\s,]+)?(?:(?:can|could|would|will) you\s+)?"
    r"(?:please\s+)?")


def words(text):
    """Lower case, no punctuation, no "hey Kevin", no "please"."""
    t = re.sub(r"[^a-z0-9' ]+", " ", str(text or "").lower())
    t = " ".join(t.replace("'", "").split())
    t = _FILLER.sub("", t)
    return re.sub(r"\s+(?:please|kevin|thanks|thank you)$", "", t).strip()


# --- weather -------------------------------------------------------------------
# Only "now" and "today" at home. The forecast here is the current period, so
# "tomorrow", "this weekend" or "in Chicago" are not matched and go to the model.

_NOW = r"(?: (?:today|now|right now|outside|out there|out|this morning|this afternoon))?"
WEATHER = [re.compile("^" + p + "$") for p in (
    r"(?:whats|what is) the (?:weather|temperature|temp)(?: like)?" + _NOW,
    r"(?:hows|how is) the weather" + _NOW,
    r"(?:weather|temperature)" + _NOW,
    r"how (?:hot|cold|warm) is it" + _NOW,
    r"is it (?:going to )?(?:rain|raining|snow|snowing|cold|hot|warm)" + _NOW,
    r"(?:will|is) it (?:going to )?(?:rain|snow)" + _NOW,
    r"do i need (?:a |an )?(?:jacket|coat|umbrella)" + _NOW,
)]


def is_weather(t):
    return any(p.match(t) for p in WEATHER)


def say_weather(w):
    """One short sentence from weather.now()'s answer."""
    temp = w.get("temp")
    head = "It is %s°%s" % (temp, w.get("unit") or "F") if temp is not None else "It is"
    text = (w.get("text") or w.get("sky") or "").strip().lower()
    out = "%s and %s." % (head, text) if text else head + "."
    chance = int(w.get("rain_chance") or 0)
    if chance:
        out += " The chance of rain is %d%%." % chance
    return out


# --- the house -----------------------------------------------------------------

# Home Assistant's agent skips words it has no slot for: it answered "what's
# the weather tomorrow" with the weather NOW. So any weather word that the
# patterns above did not take, any "later" or "for a while" ("tomorrow",
# "at five", "in 10 minutes", "for 30 minutes", "at sunset", "every day": a
# reminder, timer or errand), and any "don't" goes to the model.
_NUM = (r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
        r"fifteen|twenty|thirty|forty|fifty|sixty|ninety|a few|a couple|half)")
NOT_FOR_THE_HOUSE = re.compile(
    r"\b(?:weather|forecast|rain\w*|snow\w*|storm\w*|umbrella|jacket|coat|"
    # later, or for a while: a reminder, a timer or an errand
    r"tomorrow|tonight|later|soon|today|weekend|week|month|morning|afternoon|"
    r"evening|night|noon|midnight|sunset|sunrise|dawn|dusk|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"every|when|whenever|while|until|till|after|before|unless|if|"
    r"remind\w*|schedule\w*|timer|alarm|"
    r"at " + _NUM + r"|in " + _NUM + r"|for " + _NUM + r"|in an? (?:hour|minute)\w*|"
    r"for an? (?:hour|minute|while)\w*|" + _NUM + r" ?(?:am|pm|oclock|minutes?|hours?)|"
    # "don't", "do not", "never": the agent may skip the word and do it
    r"dont|do not|never|not|no longer|stop\w* (?:\w+ )?from)\b")


# What a small model's rewrite may start with. Locks, doors and covers are
# left out on purpose: a wrong guess there matters more than a slow answer.
REWRITE_STARTS = ("turn on ", "turn off ", "set ", "is ")
# The second ask to the house may take ha.ASSIST_WAIT * 2. It starts only
# this soon, so the whole door still answers before the app gives up.
REWRITE_DEADLINE = 3      # seconds since the first ask to the house


def done_by_house(got):
    """ha.assist's answer -> (its answer, True when it changed something), or
    None when it did not fully do the ask."""
    if not got:
        return None
    said, kind, failed, _ = got
    if kind not in ("action_done", "query_answer") or failed or not said:
        return None
    return said, kind == "action_done"


def not_understood(got):
    """True when Home Assistant's agent did not understand the sentence at
    all, so nothing in the house was touched. "No such device" is not this:
    a rewrite could then pick a device the person never named."""
    if not got:
        return False
    _, kind, failed, code = got
    return kind == "error" and code == "no_intent_match" and not failed


def usable_rewrite(t, rewritten):
    """The small model's sentence in our own word form, or None when it is
    not a plain, new, house-only command."""
    command = words(rewritten or "")
    if not command or command == t or len(command) > 120:
        return None
    if NOT_FOR_THE_HOUSE.search(command):
        return None
    if not command.startswith(REWRITE_STARTS):
        return None
    return command


def house(t):
    """Home Assistant's built-in agent did it: -> (its answer, True when it
    changed something, the sentence it was given), else None."""
    if NOT_FOR_THE_HOUSE.search(t):
        return None
    started = time.monotonic()
    got = ha.assist(t)
    done = done_by_house(got)
    if done:
        return done[0], done[1], t
    if not not_understood(got):
        return None
    command = usable_rewrite(t, quick_rewrite.rewrite(t))
    if not command:
        return None
    if time.monotonic() - started > REWRITE_DEADLINE:
        # Too late: the app might give up and ask the chat model too.
        return None
    done = done_by_house(ha.assist(command))
    if not done:
        return None
    return done[0], done[1], command


# --- the door ------------------------------------------------------------------

def answer_weather(text, forecast_now):
    """The weather now, for a phone that is locked: -> the same shape as
    answer(), or None. It never asks the house, whatever the words are."""
    t = words(text)
    if not t or len(t) > 120 or not is_weather(t):
        return None
    w = forecast_now()
    if not w:
        return None
    return {"text": say_weather(w), "kind": "weather", "detail": t}


def answer(text, forecast_now):
    """-> {"text", "kind": "weather"|"clock"|"home", "detail", "changed"?,
    "form"?} or None. "form" is the clock app's step, as clock.py writes it.

    `forecast_now()` gives weather.now()'s answer (or None). Home Assistant
    trouble is "not mine" too: the model may still manage, or say why not.
    """
    t = words(text)
    if not t or len(t) > 120:
        return None
    if is_weather(t):
        w = forecast_now()
        return {"text": say_weather(w), "kind": "weather", "detail": t} if w else None
    on_the_clock = quick_clock.answer(text)
    if on_the_clock:
        on_the_clock["kind"] = "clock"
        return on_the_clock
    try:
        got = house(t)
    except ha.Late:
        # It may have been done. Asking the model too could do it twice.
        return {"text": "I asked the house, but it was slow to answer. "
                        "Please check if it happened.",
                "kind": "home", "detail": t, "changed": True}
    except ha.Unavailable:
        return None
    if not got:
        return None
    said, changed, sentence = got
    detail = t
    if sentence != t:
        # The Activity tab shows what the house was actually asked.
        detail = "%s (as: %s)" % (t, sentence)
    return {"text": said, "kind": "home", "detail": detail, "changed": changed}
