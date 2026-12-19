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
  * Anything it does not understand, or does not fully do -- and any doubt --
    is "not mine" (None). The app then asks the chat model, exactly as
    before.

The fence for the house is Home Assistant's own: the built-in agent reaches
only what is exposed to Assist (Settings > Voice assistants > Expose). That is
the same set the chat's Home Assistant tools see, so nothing new opens up.
Adults only (server.py), like errands.
"""
import re

import ha
import quick_clock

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


def house(t):
    """Home Assistant's built-in agent did it: -> (its answer, True when it
    changed something), else None."""
    if NOT_FOR_THE_HOUSE.search(t):
        return None
    got = ha.assist(t)
    if not got:
        return None
    said, kind, failed = got
    if kind not in ("action_done", "query_answer") or failed or not said:
        return None
    return said, kind == "action_done"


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
    return {"text": got[0], "kind": "home", "detail": t, "changed": got[1]}
