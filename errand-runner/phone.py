"""phone -- Kevin changes a setting of the person's own phone: the flashlight,
Do Not Disturb, and the brightness of the screen.

Like clock.py: the server only checks the request and writes it in a fixed
form on the first line of its answer, as JSON. The Kevin app reads only that
line and changes the setting. The second line is plain words to pass on.
"""
import json

SWITCHES = {"flashlight": "The flashlight", "do_not_disturb": "Do Not Disturb"}
BRIGHTNESS_STEPS = {"up": "I made the screen brighter.",
                    "down": "I made the screen dimmer."}


def _answer(setting, value, words):
    form = json.dumps({"device": "phone", "do": setting, "value": value})
    return form + "\n" + words


def _switch(setting, value):
    if value not in ("on", "off"):
        return "Not changed. Say on or off."
    return _answer(setting, value, "%s is %s." % (SWITCHES[setting], value))


def _brightness(value):
    if value in BRIGHTNESS_STEPS:
        return _answer("brightness", value, BRIGHTNESS_STEPS[value])
    number = value.rstrip("% ")
    is_plain_number = number.isascii() and number.isdigit()
    if not is_plain_number or int(number) > 100:
        return "Not changed. Give the brightness as 0 to 100, up or down."
    percent = str(int(number))
    return _answer("brightness", percent, "The screen brightness is %s%%." % percent)


def control(setting, value):
    """The answer for one setting, or a refusal that starts with "Not"."""
    setting = str(setting or "").strip().lower().replace(" ", "_")
    value = str(value or "").strip().lower()
    if setting in SWITCHES:
        return _switch(setting, value)
    if setting == "brightness":
        return _brightness(value)
    return "Not changed. I can change the flashlight, Do Not Disturb and the brightness."
