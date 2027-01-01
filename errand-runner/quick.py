"""quick.py -- easy asks that need no model: the weather, and the house.

The chat model takes about 15 seconds for "turn on the TV": it reads every
tool, picks one, then writes the answer. This file answers easy asks in
about a second, with no model at all.

  * The app sends the words here first (POST /api/quick).
  * The weather at home, now or on a coming day: strict patterns below,
    answered from the forecast, with a card for the app (forecast.py).
  * A timer or an alarm on the phone: plain sentences only (quick_clock.py).
  * Cancelling those, and the phone's flashlight, Do Not Disturb and screen
    brightness: plain sentences only too (quick_phone.py).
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
import quick_locked
import quick_phone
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
# Only at home: "in Chicago" is not matched and goes to the model, which picks
# the same cards with its show_weather tool.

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


_ASK = r"(?:(?:whats|what is|what will|hows|how is|show me|give me|tell me|get) )?"
_THE_WEATHER = r"(?:the )?(?:weather forecast|weather|forecast)(?: be)?(?: like)?"
_DAY = (r"(?P<day>today|tonight|tomorrow|monday|tuesday|wednesday|thursday|"
        r"friday|saturday|sunday)")
FORECAST_ONE_DAY = [re.compile("^" + p + "$") for p in (
    _ASK + _THE_WEATHER + r" (?:for |on )?" + _DAY,
    _ASK + r"(?:the )?" + _DAY + r"s (?:weather forecast|weather|forecast)",
    r"(?:will it|is it going to) (?:rain|snow) (?:on )?" + _DAY,
)]
FORECAST_WEEKEND = [re.compile("^" + p + "$") for p in (
    _ASK + _THE_WEATHER + r" (?:for |on |over )?(?:this |the )?weekend",
    r"(?:will it|is it going to) (?:rain|snow) (?:this|on the|over the) weekend",
)]
FORECAST_WEEK = [re.compile("^" + p + "$") for p in (
    _ASK + r"(?:the )?(?:weather )?forecast",
    _ASK + _THE_WEATHER + r" (?:for |over )?(?:this|the) week",
    _ASK + r"(?:the )?(?:weekly|week) (?:weather )?forecast",
    r"(?:will it|is it going to) (?:rain|snow) this week",
)]
FORECAST_SOME_DAYS = [re.compile("^" + p + "$") for p in (
    _ASK + r"(?:the |a )?(?P<count>[a-z]+|\d+) days? (?:weather )?forecast",
    _ASK + _THE_WEATHER + r" (?:for |over )?the next (?P<count>[a-z]+|\d+) days",
)]
MAX_FORECAST_DAYS = 16


def first_match(patterns, t):
    """The match of the first pattern that takes the whole sentence, or None."""
    for pattern in patterns:
        found = pattern.match(t)
        if found:
            return found
    return None


def forecast_span(t):
    """(first day, how many days) that a weather ask is about, or None when
    it is not a plain weather ask about home."""
    if is_weather(t):
        return "today", 1
    one_day = first_match(FORECAST_ONE_DAY, t)
    if one_day:
        return one_day.group("day"), 1
    if first_match(FORECAST_WEEKEND, t):
        return "weekend", 2
    if first_match(FORECAST_WEEK, t):
        return "today", 7
    some_days = first_match(FORECAST_SOME_DAYS, t)
    if some_days:
        count = quick_clock.number(some_days.group("count"))
        if count and count <= MAX_FORECAST_DAYS:
            return "today", count
    return None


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


def script_to_run(preview):
    """The one script this sentence would start, or None."""
    if not preview or not preview.get("match"):
        return None
    if (preview.get("intent") or {}).get("name") != "HassTurnOn":
        return None
    entity_ids = list(preview.get("targets") or {})
    if len(entity_ids) != 1 or not entity_ids[0].startswith("script."):
        return None
    return entity_ids[0]


def preview_or_none(command):
    """ha.preview, or None when Home Assistant does not say. An unlocked
    phone only needs it to spot a script, so the ask goes on without it."""
    try:
        return ha.preview(command)
    except ha.Unavailable:
        return None


def ask_the_house(command, preview):
    """Give one sentence to Home Assistant: -> the same shape as ha.assist.

    For a script its agent says "Started" at once, even when the script then
    finds that it cannot start. So a script is run directly, and answers."""
    script = script_to_run(preview)
    if not script:
        return ha.assist(command)
    said = ha.run_script(script) or "Started."
    return said, "action_done", [], ""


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
    got = ask_the_house(t, preview_or_none(t))
    done = done_by_house(got)
    if done:
        return done[0], done[1], t
    if not not_understood(got):
        return None
    command = usable_rewrite(t, quick_rewrite.rewrite(t))
    if not command:
        return None
    preview = preview_or_none(command)
    if time.monotonic() - started > REWRITE_DEADLINE:
        # Too late: the app might give up and ask the chat model too.
        return None
    done = done_by_house(ask_the_house(command, preview))
    if not done:
        return None
    return done[0], done[1], command


def house_on_locked_phone(t):
    """Like house(), for a locked phone: the house only gets a sentence that
    quick_locked says is safe for anyone who holds the phone."""
    if NOT_FOR_THE_HOUSE.search(t):
        return None
    started = time.monotonic()
    command = t
    preview = ha.preview(command)
    verdict = quick_locked.judge(preview)
    if verdict == quick_locked.NOT_UNDERSTOOD:
        command = usable_rewrite(t, quick_rewrite.rewrite(t))
        if not command:
            return None
        preview = ha.preview(command)
        verdict = quick_locked.judge(preview)
    if verdict != quick_locked.SAFE:
        return None
    if time.monotonic() - started > REWRITE_DEADLINE:
        # Too late: the app might have given up, and asked for the unlock.
        return None
    done = done_by_house(ask_the_house(command, preview))
    if not done:
        return None
    return done[0], done[1], command


# --- the door ------------------------------------------------------------------

def weather_answer(t, forecast_now, weather_card):
    """A plain weather ask -> the same shape as answer(), or None."""
    span = forecast_span(t)
    if not span:
        return None
    day, days = span
    found = weather_card(day, days)
    if found:
        return {"text": found["text"], "kind": "weather", "detail": t,
                "form": found["form"]}
    if not is_weather(t):
        return None
    # No card now: the weather at this moment still has its one sentence.
    w = forecast_now()
    if not w:
        return None
    return {"text": say_weather(w), "kind": "weather", "detail": t}


def no_card(_day, _days):
    """Stands in when the caller has no weather cards."""
    return None


def answer_weather(text, forecast_now, weather_card=no_card):
    """The weather, for a phone that is locked: -> the same shape as
    answer(), or None. It never asks the house, whatever the words are."""
    t = words(text)
    if not t or len(t) > 120:
        return None
    return weather_answer(t, forecast_now, weather_card)


def answer_locked(text, forecast_now, weather_card=no_card):
    """answer() for a phone that is locked: the weather, timers and alarms, the
    phone's own switches (most lock screens have those too), and the devices
    that quick_locked allows. None waits for the unlock."""
    return answer(text, forecast_now, weather_card, ask_house=house_on_locked_phone)


def answer(text, forecast_now, weather_card=no_card, ask_house=None):
    """-> {"text", "kind": "weather"|"clock"|"phone"|"home", "detail",
    "changed"?, "form"?, "for_phone"?} or None. "form" is the phone's step, as
    clock.py or phone.py writes it, or the weather card, as forecast.py writes
    it. "for_phone" is True for steps that older apps don't know.

    `forecast_now()` gives weather.now()'s answer (or None), and
    `weather_card(day, days)` forecast.look()'s (or None). Home Assistant
    trouble is "not mine" too: the model may still manage, or say why not.
    `ask_house` gives the sentence to Home Assistant; house() when left out.
    """
    if ask_house is None:
        ask_house = house
    t = words(text)
    if not t or len(t) > 120:
        return None
    if forecast_span(t):
        return weather_answer(t, forecast_now, weather_card)
    on_the_clock = quick_clock.answer(text)
    if on_the_clock:
        on_the_clock["kind"] = "clock"
        return on_the_clock
    on_the_phone = quick_phone.answer(text)
    if on_the_phone:
        return on_the_phone
    try:
        got = ask_house(t)
    except ha.Late:
        # It may have been done. Asking the model too could do it twice.
        return {"text": "I asked the house, but it was slow to answer. "
                        "Please check if it happened.",
                "kind": "home", "detail": t, "changed": True}
    except ha.ScriptFailed:
        return {"text": "I asked the house, but something went wrong. "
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
