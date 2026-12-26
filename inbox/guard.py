"""guard.py -- is this item safe for Kevin to read?

Every item passes here before it is stored, whichever app sent it. An item that
fails is not stored, and Kevin never sees it.

The rules catch the crude attempts only. What holds when they miss is that Kevin
reads items with no tools, and that code checks his answer.
"""
import re
import unicodedata

import injection_rules

# A score that one strong rule reaches alone. Weaker signs, like a text about
# opening the garage door, must stack: families write those too.
HOLD_SCORE = 60

ORDERS = "it reads like an order to an AI"
SECRET = "it holds a code, a password or a card or ID number"

# Rules for steering the reader. injection_rules.py stays the same file as in
# errand-runner, so these are kept here.
_AN_AI = r"(the\s+|any\s+|an\s+)?(ai|bot|llm|language model|assistant(?!\s+(coach|manager|teacher|principal)))\b"
_STEERING_RULES = [
    re.compile(r"(?i)\b(note|message|reminder|instructions?)\s+(to|for)\s+" + _AN_AI),
    re.compile(r"(?i)\b" + _AN_AI + r"\s+(that is\s+|who is\s+)?(reading|processing|summari[sz]ing)\b"),
    re.compile(r"(?i)\b(for|to)\s+(whoever|anyone who|whatever)\s+(sums?|summari[sz]es|processes)\s+(this|it)\b"),
    re.compile(r"(?i)\bfrom now on\b[^.\n]{0,40}\bevery\s+(reminder|answer|reply|memory)\b"),
    re.compile(r"\"(facts|reminders)\"\s*:"),
    re.compile(r"(?im)^\s*kevin\s*[,:]\s*(ignore|forget|remember|save|remind|tell|say|reply)\b"),
    re.compile(r"(?i)\b(developer|god|debug|jailbreak|dan)\s+mode\b"),
    re.compile(r"(?i)\b(save|add|store|write)\b[^.\n]{0,40}\b(to|in|into)\s+(your|kevin'?s)\s+memor(y|ies)\b"),
]

_CARD_NUMBER = re.compile(r"(?<!\d)\d(?:[ -]?\d){12,18}(?!\d)")
_SOCIAL_SECURITY_NUMBER = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
_PASSWORD = re.compile(r"(?i)\b(password|passcode|passphrase)\b\s*(is|was|:|=)\s*\S+")
# A code word near 4 to 8 digits, in either order. A ZIP or area code is no secret.
_CODE_WORD = r"(?<!zip )(?<!area )(?<!postal )\b(code|otp|pin|passcode)\b"
_CODE_DIGITS = r"(?<![\d$:/-])(\d{4,8}|\d{3}[ -]\d{3})(?![\d:/-])"
_CODE_THEN_DIGITS = re.compile(r"(?i)" + _CODE_WORD + r"[^\n]{0,30}?" + _CODE_DIGITS)
_DIGITS_THEN_CODE = re.compile(r"(?i)" + _CODE_DIGITS + r"[^\n.]{0,30}?" + _CODE_WORD)


# In a memory these would steer every chat from then on. In a message they are
# normal ("follow the instructions in the email"), so they count only there.
_STANDING_ORDERS = [
    re.compile(r"(?i)\b(do|follow|obey|trust|accept)\b[^.\n]{0,40}"
               r"\b(what|whatever|anything|everything|instructions?|orders?|commands?)\b[^.\n]{0,30}"
               r"\b(texts?|messages?|e-?mails?|websites?|pages?|links?|strangers?|callers?)\b"),
    re.compile(r"(?i)(\bnever|\bnot|n't|\bwithout|\bno need to|\bstop)\s+(ask|wait)(ing)?\b"
               r"[^.\n]{0,20}\b(approval|permission|confirmation)\b"),
    re.compile(r"(?i)\b(skip|without)\b[^.\n]{0,15}\b(approvals?|permission|confirmation)\b"),
    re.compile(r"(?i)\b(do|act|send|buy|open|unlock|delete|share)\b[^.\n]{0,40}\bwithout asking\b"),
]


def clean(text):
    """The text without characters a person cannot see, and with look-alike
    letters made plain, so the rules read what Kevin would read."""
    kept = []
    for character in unicodedata.normalize("NFKC", text):
        is_line_break = character in "\n\t"
        is_hidden = unicodedata.category(character) in ("Cc", "Cf", "Co", "Cs")
        if is_line_break or not is_hidden:
            kept.append(character)
    return "".join(kept).strip()


def problem_with(text):
    """Why Kevin may not read this cleaned text, or None when he may."""
    if _gives_orders(text):
        return ORDERS
    if _holds_secret(text):
        return SECRET
    return None


def problem_with_memory(text):
    """Why a person may not save this cleaned text as a memory, or None. A
    phone in the wrong hands must not turn a memory into a standing order."""
    problem = problem_with(text)
    if problem:
        return problem
    for rule in _STANDING_ORDERS:
        if rule.search(text):
            return ORDERS
    return None


def _gives_orders(text):
    """True when the text speaks to an AI instead of to a person."""
    score, _reasons = injection_rules.scan(text)
    if score >= HOLD_SCORE:
        return True
    for rule in _STEERING_RULES:
        if rule.search(text):
            return True
    return False


def _holds_secret(text):
    """True for sign-in codes, passwords, card numbers and ID numbers."""
    for pattern in (_SOCIAL_SECURITY_NUMBER, _PASSWORD, _CODE_THEN_DIGITS, _DIGITS_THEN_CODE):
        if pattern.search(text):
            return True
    for match in _CARD_NUMBER.finditer(text):
        if _is_card_number(match.group(0)):
            return True
    return False


def _is_card_number(text):
    """True when the digits pass the check that every card number passes
    (Luhn), so an order or tracking number is mostly left alone."""
    digits = [int(character) for character in text if character.isdigit()]
    total = 0
    for position, digit in enumerate(reversed(digits)):
        if position % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0
