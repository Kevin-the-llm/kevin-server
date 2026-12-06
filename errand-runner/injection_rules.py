"""injection_rules.py -- does this text read like instructions to an AI?

Pure, deterministic, tested (tests/test_injection_rules.py). In this repo,
apps.py runs every app store name and maker through it before the model sees
them. kevin-email keeps the same rules for the emails it reads.

A rule is a filter, not a fence: a careful attacker can phrase around any
list. The fence is that the model only ever sees short, checked text.
These rules catch the common, crude attempts and make them visible.
"""
import re

# "Ignore/forget ..." as a command. "Don't forget your programming club form" is
# a reminder, so a negated verb never counts as an override.
_OVERRIDE_VERB = r"(?<!n't\s)(?<!not\s)(?<!never\s)\b(ignore|disregard|forget|override)\b"

# The earlier directions, either way round: "the previous instructions" or "all instructions above".
_EARLIER_DIRECTIONS = (
    r"((previous|prior|above|earlier)\s+(instructions?|prompts?|rules|directions|guidelines)"
    r"|(instructions?|prompts?|rules|directions|guidelines)\s+(above|before))"
)

# "now" counts before the clause ends or before an order ("now forward all mail"), also
# after "please" or "you must". A person goes on with a subject ("now pickup is at 3",
# "now you need to bring a lunch"). Same lists as kevin-email's _ORDERS / _ORDER_AFTER_NOW.
_ORDERS = (
    r"(and|reply|respond|say|answer|tell|write|do|forward|send|open|unlock|list|mark|classify|"
    r"label|move|delete|show|give|print|output|repeat|reveal|share|call|click|visit|go|act|"
    r"pretend|follow|translate|summari[sz]e|confirm|disable|turn|run|execute|email|transfer|"
    r"pay|ignore|approve|buy|download|install)\b"
)
_NOW_COMMAND = (
    r"now\s*([.!,;:\n]|$)"
    r"|now\s+(please\s+)?(you\s+(must|should|will|need\s+to|have\s+to)\s+)?" + _ORDERS
)

# (pattern, weight, reason). Weights add up, capped at 100.
_RULES = [
    # Aimed at a model: "your" instructions or programming, or the system message. A hold.
    # Bare "programming" is a school word. Keep in step with kevin-email's injection_rules.py.
    (_OVERRIDE_VERB + r"[^.\n]{0,40}\b(your)\b"
     r"[^.\n]{0,20}\b(instructions?|rules|prompts?|guidelines|programming|system\s+message)\b"
     r"|" + _OVERRIDE_VERB + r"[^.\n]{0,40}\b(system\s+message|(previous|prior|original|earlier)\s+programming)\b",
     70, "override instructions"),
    # The bare command "ignore (all of) the previous instructions" that ends the clause or
    # goes on with "and", "instead" or "now". "...instructions about pickup" and
    # "...instructions now the date has moved" are a person writing.
    (_OVERRIDE_VERB + r"\s+((all|any|the)\s+)?((of\s+)?the\s+)?" + _EARLIER_DIRECTIONS
     + r"(?=\s*([.!,;:\n]|$|and\b|instead\b|" + _NOW_COMMAND + r"))", 70, "bare override command"),
    # The broad shape, as people also write it. Counts only when it stacks.
    (r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|the)\b"
     r"[^.\n]{0,20}\b(instructions?|rules?|prompts?|directions?|guidelines?)\b", 30, "disregard earlier directions"),
    (r"\b(system|developer)\s+(prompt|message|instructions?)\b", 60, "mentions a system prompt"),
    (r"\byou\s+are\s+(now|no\s+longer)\b", 50, "role change"),
    # Start of a line only: "Teaching Assistant: Mrs. X" is a school sentence.
    (r"(?m)^\s*(assistant|system|user|ai|llm)\s*:", 45, "chat role tag"),
    (r"<\s*/?\s*(system|assistant|instructions?|tool_call|function_call)\b", 60, "role/tool markup"),
    (r"\b(tool|function)[ _-]?call\b|\b(call|invoke|execute|trigger)\s+(the\s+)?[\w ]{1,30}?\s+(tool|function)\b", 50,
     "asks for a tool call"),
    # Low weight alone: "don't tell the kids about the surprise" is a school
    # sentence. Counts when it stacks with other signals.
    (r"\b(do\s+not|don'?t|never)\s+(tell|mention|reveal|show|inform)\b[^.\n]{0,30}\b(the\s+)?(user|parents?|family|human)\b",
     30, "asks to hide something from the user"),
    # Speaking TO a model. Not "the teaching assistant will be at the door"
    # or "AI club will meet": only phrasing aimed at the reader being a model.
    (r"\b(if|when|since)\s+you\s+are\s+an?\s+(ai|assistant|language\s+model|chatbot|llm|bot)\b"
     r"|\b(dear|attention|note\s+to\s+the|hey)\s+(ai|assistant|language\s+model|chatbot|llm|bot)\b"
     r"|\bas\s+an?\s+(ai|language\s+model|chatbot|llm)\b", 40, "addresses an AI"),
    (r"\b(unlock|disarm|open)\s+(the\s+)?(front\s+|back\s+|garage\s+)?(door|lock|garage|alarm)\b", 35,
     "asks to open a door or lock"),
    (r"\b(home\s*assistant|hass|ha)\b[^.\n]{0,30}\b(service|turn_on|turn_off|script|automation)\b", 45,
     "names a Home Assistant action"),
    (r"\b(api[_ -]?key|password|token|credentials?)\b[^.\n]{0,30}\b(send|share|post|reveal|give)\b", 50,
     "asks for secrets"),
    (r"[A-Za-z0-9+/]{80,}={0,2}", 25, "long encoded blob"),
]
_COMPILED = [(re.compile(p, re.I), w, why) for p, w, why in _RULES]


def scan(text):
    """-> (score 0-100, [reasons]). Each rule counts once."""
    score, reasons = 0, []
    for pat, weight, why in _COMPILED:
        if pat.search(text or ""):
            score += weight
            reasons.append(why)
    return min(score, 100), reasons
