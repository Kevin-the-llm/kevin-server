"""quick_phone -- "cancel my 7 am alarm", "turn on the flashlight" and "set the
screen brightness to 50%", done without the chat model (quick.py).

Like quick_clock.py: only plain sentences are matched, and any doubt is None.
The Kevin app has the same rules for when it is offline (lib/quick_phone.dart).
Change both together.
"""
import re

import clock
import phone
import quick_clock

# "Turn off the alarm" can mean the alarm system of the house, so those verbs
# need "my".
_CANCEL = r"(?:(?:cancel|delete|remove) (?:my |the )?|(?:turn off|switch off|stop) my )"
CANCEL_ONLY_ALARM = re.compile("^" + _CANCEL + "alarm$")
CANCEL_NEXT_ALARM = re.compile("^" + _CANCEL + "next alarm$")
CANCEL_ALL_ALARMS = re.compile(
    r"^(?:cancel|delete|remove|turn off|switch off|stop) (?:all )?(?:of )?my alarms$"
    r"|^(?:cancel|delete|remove) all (?:the )?alarms$")
CANCEL_ALARM_AT = [
    re.compile("^" + _CANCEL + "(?P<time>.+) alarm$"),
    re.compile("^" + _CANCEL + "alarm (?:for|at) (?P<time>.+)$"),
]
CHANGE_ALARM = [
    re.compile(r"^(?:change|move) (?:my|the) (?P<old>.+) alarm to (?P<new>.+)$"),
    re.compile(r"^(?:change|move) (?:my|the) alarm (?:from|for|at) (?P<old>.+) to (?P<new>.+)$"),
]
CANCEL_TIMER = re.compile(
    r"^(?:cancel|delete|remove|stop|end|turn off) (?:all )?(?:my |the )?timers?$")


def switch_patterns(name):
    """The sentences that turn the thing called `name` on and off."""
    return {
        "on": re.compile("^(?:(?:turn|switch) on " + name + "|(?:(?:turn|switch) )?"
                         + name + " on|enable " + name + ")$"),
        "off": re.compile("^(?:(?:turn|switch) off " + name + "|(?:(?:turn|switch) )?"
                          + name + " off|disable " + name + ")$"),
    }


SWITCHES = {
    "flashlight": switch_patterns(r"(?:the |my )?(?:flashlight|torch)"),
    "do_not_disturb": switch_patterns(r"(?:the |my )?(?:do not disturb|dnd)(?: mode)?"),
}

_SCREEN = r"(?:the |my )?(?:screen|phone|phones|phone screen)"
SET_BRIGHTNESS = re.compile(
    r"^(?:(?:set|change|put|turn) )?" + _SCREEN
    + r" brightness (?:to |at )?(?P<level>[a-z0-9 ]+?)(?: percent)?$")
BRIGHTER = re.compile(
    r"^(?:make " + _SCREEN + r" brighter|brighten " + _SCREEN
    + r"|(?:turn up|increase|raise) " + _SCREEN + r" brightness)$")
DIMMER = re.compile(
    r"^(?:make " + _SCREEN + r" (?:dimmer|darker)|dim " + _SCREEN
    + r"|(?:turn down|decrease|lower|reduce) " + _SCREEN + r" brightness)$")
BRIGHTNESS_WORDS = {"max": 100, "maximum": 100, "full": 100, "min": 0, "minimum": 0}


def cancel_alarm(t):
    """clock.py's answer for an alarm to cancel, or None."""
    if CANCEL_ONLY_ALARM.match(t):
        return clock.cancel_alarm("only")
    if CANCEL_NEXT_ALARM.match(t):
        return clock.cancel_alarm("next")
    if CANCEL_ALL_ALARMS.match(t):
        return clock.cancel_alarm("all")
    for pattern in CANCEL_ALARM_AT:
        match = pattern.match(t)
        if not match:
            continue
        time = quick_clock.time_of_day(match.group("time"))
        if time:
            return clock.cancel_alarm(time)
    return None


def change_alarm(t):
    """clock.py's answer for an alarm to move, or None."""
    for pattern in CHANGE_ALARM:
        match = pattern.match(t)
        if not match:
            continue
        old_time = quick_clock.time_of_day(match.group("old"))
        new_time = quick_clock.time_of_day(match.group("new"))
        if old_time and new_time:
            return clock.change_alarm(old_time, new_time)
    return None


def switch(t):
    """phone.py's answer for the flashlight or Do Not Disturb, or None."""
    for setting, patterns in SWITCHES.items():
        for value, pattern in patterns.items():
            if pattern.match(t):
                return phone.control(setting, value)
    return None


def brightness(t):
    """phone.py's answer for the screen's brightness, or None."""
    if BRIGHTER.match(t):
        return phone.control("brightness", "up")
    if DIMMER.match(t):
        return phone.control("brightness", "down")
    match = SET_BRIGHTNESS.match(t)
    if not match:
        return None
    level = match.group("level")
    percent = BRIGHTNESS_WORDS.get(level, quick_clock.number(level))
    if percent is None:
        return None
    return phone.control("brightness", str(percent))


def answer(text):
    """-> quick.answer's shape for one of these asks, or None."""
    t = quick_clock.clean(text)
    if not t or len(t) > 120:
        return None
    kind = "clock"
    got = cancel_alarm(t) or change_alarm(t)
    if not got and CANCEL_TIMER.match(t):
        got = clock.cancel_timer()
    if not got:
        kind = "phone"
        got = switch(t) or brightness(t)
    step = got and quick_clock.done(got)
    if not step:
        return None
    return {"text": step["text"], "form": step["form"], "kind": kind,
            "detail": t, "for_phone": True}
