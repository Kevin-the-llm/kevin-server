"""people.py -- who is who. A person's key is the whole email address.

Before 0.3.0 the key was only the part before the @, so two accounts with
the same name there were one person. old_owner_key() is kept to move old
rows, files and settings to the new key.
"""
import os
import re


def owner_key(email):
    """A person's key: the whole email address, lower case. "" when it is
    not one address."""
    address = (email or "").strip().lower()
    local, at_sign, domain = address.partition("@")
    if not local or not at_sign or not domain or "@" in domain:
        return ""
    if len(address) > 254 or any(character.isspace() for character in address):
        return ""
    return address


def old_owner_key(email):
    """The key used before 0.3.0: the part before the @ as a slug."""
    local = (email or "").split("@")[0]
    return re.sub(r"[^a-z0-9]+", "-", local.strip().lower()).strip("-")[:64]


def owners_from(text):
    """The owner keys in a comma-separated setting. An entry that is not an
    email address stops the start: it would match nobody, silently."""
    owners = set()
    for entry in text.split(","):
        if not entry.strip():
            continue
        key = owner_key(entry)
        if not key:
            raise ValueError(
                "owners must be whole email addresses, not %r" % entry.strip())
        owners.add(key)
    return frozenset(owners)


SYSTEM_KEY = "system"


def old_keys_to_move(owners):
    """{old key: new key} for every owner whose old key is theirs alone. Two
    owners with the same old key cannot be told apart, so neither is moved."""
    seen = {}
    for owner in owners:
        seen.setdefault(old_owner_key(owner), []).append(owner)
    moves = {}
    for old_key, new_keys in seen.items():
        # "system" owns the worker's own log rows, never a person's.
        if old_key and old_key != SYSTEM_KEY and len(new_keys) == 1:
            moves[old_key] = new_keys[0]
    return moves


OWNERS = owners_from(os.environ.get("ERRAND_OWNERS", ""))
