"""voice.py -- the app's ears and mouth.

The Kevin app can hold a spoken conversation. The app records a sentence
and sends the sound here; this file gives back the words (hear). The app
sends the words of an answer; this file gives back the sound (say).

Both jobs are done by the speech programs that already run in this house
(Whisper to hear, Piper to speak), through Home Assistant, which is the one
door this service already has to the house. Nothing leaves the house: say()
refuses any voice that is not one of the local ones, because Home Assistant
also knows cloud voices.

Nothing here reads the words for meaning, and nothing is kept: no sound and
no text is written to disk or to the log.
"""
import os
import re
import struct

import ha

STT = os.environ.get("VOICE_STT", "stt.faster_whisper")
TTS = os.environ.get("VOICE_TTS", "tts.piper")
LOCAL_TTS = ("tts.piper",)          # voices that run in the house
RATE = 16000                        # what the app records at
MAX_AUDIO = 4 * 1024 * 1024         # about two minutes of speech
MAX_TEXT = 600                      # characters said in one go

# The voices a person may pick for Kevin (the app's Settings), all Piper
# voices that run in the house. The first is Kevin's voice until one is picked.
VOICES = {
    "en_US-hfc_female-medium": "Female, clear (Kevin's first voice)",
    "en_US-hfc_male-medium": "Male",
    "en_US-amy-medium": "Female, bright",
    "en_US-ryan-medium": "Male, calm",
}
DEFAULT_VOICE = "en_US-hfc_female-medium"


class Refused(ValueError):
    """The sound or the text is not something this service takes."""


def wav_info(data):
    """(sample rate, channels, bits) of a plain PCM .wav file, or None."""
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    at = 12
    while at + 8 <= len(data):
        name, size = data[at:at + 4], struct.unpack("<I", data[at + 4:at + 8])[0]
        if name == b"fmt " and size >= 16:
            kind, channels, rate, _, _, bits = struct.unpack(
                "<HHIIHH", data[at + 8:at + 24])
            return (rate, channels, bits) if kind == 1 else None
        at += 8 + size + (size & 1)
    return None


def with_sizes(data):
    """A .wav file with the true sizes written in its head.

    The speech program sends its sound as a stream: it does not know the
    length when it writes the head, so the head says "0 bytes of sound". A
    phone believes that number and plays nothing, with no error. The sound
    is all there, so the right numbers are put in here.
    """
    if len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data
    at = 12
    while at + 8 <= len(data):
        name, size = data[at:at + 4], struct.unpack("<I", data[at + 4:at + 8])[0]
        if name == b"data":
            real = len(data) - at - 8
            return (data[:4] + struct.pack("<I", len(data) - 8) + data[8:at + 4]
                    + struct.pack("<I", real) + data[at + 8:])
        at += 8 + size + (size & 1)
    return data


def hear(audio, call=None):
    """The words in a recording. `audio` is a 16-bit mono .wav file at
    16 kHz: the one shape the speech program in the house takes."""
    if len(audio) > MAX_AUDIO:
        raise Refused("the recording is too long")
    info = wav_info(audio)
    if info != (RATE, 1, 16):
        raise Refused("send a 16-bit mono .wav file at 16 kHz")
    _, raw = (call or ha.raw)("POST", "/api/stt/" + STT, audio, {
        "X-Speech-Content": "format=wav; codec=pcm; sample_rate=%d; "
                            "bit_rate=16; channel=1; language=en" % RATE})
    out = ha.json.loads(raw or b"{}")
    if out.get("result") != "success":
        return ""
    return " ".join(str(out.get("text") or "").split())[:2000]


def spoken(text):
    """`text` as it is said out loud: no signs that a voice would read as
    "star star" or as a web address, and not longer than MAX_TEXT."""
    t = str(text or "")
    t = re.sub(r"```.*?```", " ", t, flags=re.S)             # code blocks
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", t)              # pictures
    t = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t)           # links: the words
    t = re.sub(r"https?://\S+|www\.\S+", " ", t)
    t = re.sub(r"(?m)^\s*([-*•]|\d+[.)])\s+", "", t)         # list marks
    t = re.sub(r"(?m)^\s*#+\s*", "", t)                      # headings
    t = re.sub(r"[*_`~|>#]", "", t)
    # Signs outside the plain letters of the world's alphabets: pictures
    # (emoji) and the like. A voice reads them as their long names.
    t = re.sub(r"[^\w\s.,;:!?'’\"()%$&/+=°-]", " ", t)
    t = " ".join(t.split())
    if len(t) > MAX_TEXT:
        cut = t[:MAX_TEXT]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        t = cut[:end + 1] if end > MAX_TEXT // 2 else cut
    return t


def tts_options(rate=None, voice=None):
    """Home Assistant's options for one sound: wav, and the voice if chosen."""
    options = {"preferred_format": "wav"}
    if rate:
        options["preferred_sample_rate"] = rate
        options["preferred_sample_channels"] = 1
    if voice:
        options["voice"] = voice
    return options


def say(text, call=None, engine=None, rate=None, voice=None):
    """(content type, sound) for `text`, in a voice that runs in the house.
    `voice`: one of VOICES; None is Piper's own default."""
    engine = TTS if engine is None else engine
    if not engine.startswith(LOCAL_TTS):
        raise Refused("this voice is not one of the house's own")
    if voice is not None and (not isinstance(voice, str) or voice not in VOICES):
        raise Refused("that voice is not one Kevin has")
    words = spoken(text)
    if not words:
        raise Refused("there is nothing to say")
    call = call or ha.raw
    _, raw = call("POST", "/api/tts_get_url", ha.json.dumps({
        "engine_id": engine, "message": words,
        "options": tts_options(rate, voice)}).encode(),
        {"Content-Type": "application/json"})
    path = str(ha.json.loads(raw).get("path") or "")
    if not path.startswith("/api/tts_proxy/"):
        raise ha.Unavailable("Home Assistant made no sound.")
    ctype, sound = call("GET", path, None, {})
    return ctype or "audio/wav", with_sizes(sound)
