"""quick_locked -- what a locked phone may do in the house (quick.py).

Anyone who picks up the phone can talk to Kevin on the lock screen. So a
sentence for the house is first shown to Home Assistant's own matcher, which
says what it WOULD do and does nothing (ha.preview). It runs only when all of
that is on the lists below. Locks, garage doors and other covers, alarm
systems, people, lists and anything not named here wait for the unlock.

LOCKED_PHONE_ENTITIES names more that is safe, like a script that starts the
dishwasher. A script can do anything, so none is allowed without its name.
"""
import os

SAFE_DOMAINS = {"light", "switch", "fan", "climate", "media_player", "vacuum",
                "humidifier"}
MORE_SAFE_ENTITIES = {
    name.strip() for name in os.environ.get("LOCKED_PHONE_ENTITIES", "").split(",")
    if name.strip()}

# These reach any kind of device, so every device they would touch is checked.
CHECKED_INTENTS = {"HassTurnOn", "HassTurnOff", "HassGetState"}
# Home Assistant lets each of these reach only one kind of device, all safe.
SAFE_INTENTS = {
    "HassLightSet", "HassFanSetSpeed",
    "HassClimateSetTemperature", "HassClimateGetTemperature", "HassClimateSetFanMode",
    "HassMediaPause", "HassMediaUnpause", "HassMediaNext", "HassMediaPrevious",
    "HassMediaPlayerMute", "HassMediaPlayerUnmute",
    "HassSetVolume", "HassSetVolumeRelative",
    "HassVacuumStart", "HassVacuumReturnToBase"}

# A garage opener or a gate can be wired up as a plain switch.
ENTRY_WORDS = {"door", "doors", "garage", "gate", "lock", "opener", "alarm", "siren"}
LIGHT_WORDS = {"light", "lights", "lamp"}

SAFE = "safe"
NEEDS_UNLOCK = "needs unlock"
NOT_UNDERSTOOD = "not understood"


def is_safe_entity(entity_id):
    """True when anyone who holds the phone may use this device."""
    if entity_id in MORE_SAFE_ENTITIES:
        return True
    domain, _, name = entity_id.partition(".")
    if domain not in SAFE_DOMAINS:
        return False
    if domain != "switch":
        return True
    name_words = set(name.split("_"))
    if name_words & LIGHT_WORDS:
        return True
    return not name_words & ENTRY_WORDS


def judge(preview):
    """ha.preview's answer -> SAFE, NEEDS_UNLOCK or NOT_UNDERSTOOD."""
    if not preview:
        return NOT_UNDERSTOOD
    if not preview.get("match"):
        # No such device or room. Home Assistant would guess, and the guess
        # can be a lock. A rewrite could pick a device nobody named.
        return NEEDS_UNLOCK
    # A sentence trigger of an automation has no intent: it can do anything.
    intent = (preview.get("intent") or {}).get("name")
    if intent in SAFE_INTENTS:
        return SAFE
    if intent not in CHECKED_INTENTS:
        return NEEDS_UNLOCK
    entity_ids = list(preview.get("targets") or {})
    if not entity_ids:
        return NEEDS_UNLOCK
    for entity_id in entity_ids:
        if not is_safe_entity(entity_id):
            return NEEDS_UNLOCK
    return SAFE
