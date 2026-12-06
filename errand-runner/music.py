"""music -- what Kevin may ask the music app on the person's own device.

The server plays nothing. A tool here only checks the request and writes it
down in a fixed form; the Kevin app on the phone or tablet reads that form
in Kevin's answer and tells YouTube Music on the same device what to do.
So the model never reaches the device: it can only fill in this form.

The first line of each answer is the form, as JSON. The app reads only that
line. The second line is plain words for the model to pass on.
"""
import json
import re

ACTIONS = {
    "pause": "pauses the music",
    "resume": "plays the music again",
    "next": "skips to the next song",
    "previous": "goes back to the song before",
    "volume_up": "turns the music up",
    "volume_down": "turns the music down",
}
# What people say for an action, so a small slip of the model still works.
SAME = {"stop": "pause", "play": "resume", "unpause": "resume",
        "skip": "next", "back": "previous", "louder": "volume_up",
        "quieter": "volume_down", "softer": "volume_down"}
MAX_SEARCH = 100


def _clean(text):
    """One line of printable text, at most MAX_SEARCH letters."""
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", str(text or ""))
    return " ".join(text.split())[:MAX_SEARCH]


def play(search):
    """The answer for "play <search>", or a refusal that starts with "Not"."""
    search = _clean(search)
    if len(search) < 2:
        return "Not played. Say what to play: a song, a singer, a band or a kind of music."
    form = json.dumps({"device": "music", "do": "play", "search": search})
    return form + "\nThe music app on this phone or tablet now plays: %s." % search


def control(action):
    """The answer for one of ACTIONS, or a refusal that starts with "Not"."""
    word = re.sub(r"[^a-z_]", "", str(action or "").lower().replace(" ", "_"))
    word = SAME.get(word, word)
    if word not in ACTIONS:
        return "Not done. Use one of: %s." % ", ".join(ACTIONS)
    form = json.dumps({"device": "music", "do": word})
    return form + "\nThe music app on this phone or tablet %s." % ACTIONS[word]
