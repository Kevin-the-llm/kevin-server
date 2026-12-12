"""nudges.py -- a short "you may want to know" message, four a day at most.

When: a planned nudge at each NUDGE_HOURS (6 AM and 5 PM), with up to
SLOT_ITEMS things in it. Between those, an ad hoc pass every ADHOC_MINUTES
sends only what is new AND urgent ("soon"): a to-do due tomorrow that was
something on Kevin's calendar in the next 3 hours. Ad hoc nudges never take
the room of a planned nudge that is still to come today.

Python gathers the facts (the candidates). The model only picks which two
matter most and says them in a friendly sentence -- and it has NO tools here,
so nothing it reads can make it act. If the model is busy, away (a picture is
being made on the same graphics card) or answers nonsense, Python sends its
own plain wording instead. A nudge is never lost because the model was not
there.

Limits, all enforced here in Python:
  * at most MAX_PER_DAY nudges per person per day (asked-for reminders and
    fired errands are not nudges and do not count);
  * a candidate is told once (its key is remembered);
  * a muted word drops every candidate that contains it;
  * quiet hours and dry-run are handled by push.py, like any other message.

Who gets what: the shared sources (the assistant's calendar and to-do list,
the forecast, household memories) go to every errand owner. A PERSONAL
memory with a date in the next week goes to its owner and to nobody else: it
is read as that owner, kept in that owner's own candidate list, and logged
under that owner, whose phone topic only that owner can read.
"""
import datetime as dt
import json
import os
import re
import urllib.request

import addons
import ha
import push
import store
import worker

# The model is reached through the chat server, never Ollama itself: a
# LibreChat agent or an Open WebUI model with no tools (see kevin-deploy).
# Unset = plain wording only.
CHAT_URL = os.environ.get("CHAT_URL", "").rstrip("/")
# Both chat servers take OpenAI-style chat requests, each at its own path:
# LibreChat for an agent, Open WebUI for a model.
NUDGE_PATHS = {"librechat": "/api/agents/v1/chat/completions",
               "openwebui": "/api/chat/completions"}
CHAT_SERVER = os.environ.get("CHAT_SERVER", "librechat")
NUDGE_AGENT = os.environ.get("NUDGE_AGENT_ID", "")
NUDGE_KEY = os.environ.get("NUDGE_API_KEY", "")
TIMES = [int(h) for h in os.environ.get("NUDGE_HOURS", "6,17").split(",") if h]
MAX_PER_DAY = 4
SLOT_ITEMS = 3          # things in one planned nudge
ADHOC_MINUTES = int(os.environ.get("NUDGE_ADHOC_MINUTES", "30"))
SOON = dt.timedelta(hours=3)
MONTHS = ("january february march april may june july august september "
          "october november december").split()


def _dates_in(text, today):
    """Dates a sentence names, as date objects (ISO, or 'December 3')."""
    out = []
    for m in re.finditer(r"\b(20\d\d)-(\d\d)-(\d\d)\b", text):
        try:
            out.append(dt.date(*map(int, m.groups())))
        except ValueError:
            pass
    for m in re.finditer(r"\b(%s)\s+(\d{1,2})\b" % "|".join(MONTHS), text.lower()):
        month, day = MONTHS.index(m.group(1)) + 1, int(m.group(2))
        for year in (today.year, today.year + 1):
            try:
                d = dt.date(year, month, day)
            except ValueError:
                continue
            if d >= today:
                out.append(d)
                break
    return out


def candidates(now, events, forecast, todos, facts):
    """Things worth a nudge, most pressing first. Pure: no network here."""
    today, out = now.date(), []
    for ev in events:                               # next 48 hours
        out.append({"key": "event|%s|%s" % (ev.get("summary"), ev.get("start")),
                    "rank": 1, "soon": _starts_soon(ev.get("start"), now),
                    "text": "On Kevin's calendar: %s, %s." % (
                        str(ev.get("summary", "an event"))[:80],
                        str(ev.get("start", ""))[:16].replace("T", " "))})
    for p in forecast[:4]:                          # about the next two days
        rain = (p.get("probabilityOfPrecipitation") or {}).get("value") or 0
        temp, name = p.get("temperature"), p.get("name") or "Soon"
        day = p.get("startTime", "")[:10]
        if rain >= 70:
            out.append({"key": "rain|%s|%s" % (day, name), "rank": 2,
                        "text": "%s: %d%% chance of rain." % (name, rain)})
        if temp is not None and temp <= 32:
            out.append({"key": "freeze|%s|%s" % (day, name), "rank": 2,
                        "text": "%s: the temperature drops to %s." % (name, temp)})
    for fact in facts:                              # dated household memories
        for d in _dates_in(fact, today):
            if 0 <= (d - today).days <= 7:
                out.append({"key": "fact|%s|%s" % (d, fact[:40]), "rank": 3,
                            "text": "Coming up %s: %s" % (d.isoformat(), fact[:160])})
                break
    if len(todos) >= 5:
        out.append({"key": "todos|%s" % today.isocalendar()[1], "rank": 4,
                    "text": "Kevin's to-do list has %d open items."
                            % len(todos)})
    return sorted(out, key=lambda c: c["rank"])


def _starts_soon(start, now):
    try:
        at = dt.datetime.fromisoformat(str(start))
    except ValueError:
        return False
    if at.tzinfo is None:
        at = at.replace(tzinfo=now.tzinfo)
    return dt.timedelta(0) <= at - now <= SOON


def choose(cands, told, muted, room):
    """Drop what was told or muted; keep the top `room`."""
    fresh = [c for c in cands if c["key"] not in told
             and not any(m in c["text"].lower() for m in muted)]
    return fresh[:max(room, 0)]


def word(picked, ask=None):
    """The model's friendlier wording, or the plain text if it cannot help.

    The model gets the picked facts and nothing else: no tools, no web text,
    no way to act. Its answer is used only if it is a list of the right
    length with short strings.
    """
    plain = [c["text"] for c in picked]
    if not picked or not model_configured():
        return plain
    prompt = ("Rewrite each line as one short, friendly reminder. "
              "Keep every fact, date and number exactly. No greetings. Answer "
              "with a JSON list of %d strings, in the same order.\n\n%s"
              % (len(plain), "\n".join("- " + t for t in plain)))
    try:
        said = (ask or _ask_model)(prompt)
        out = json.loads(said[said.index("["): said.rindex("]") + 1])
    except Exception:  # noqa: BLE001 -- busy, evicted, or not JSON: stay plain
        return plain
    ok = (isinstance(out, list) and len(out) == len(plain)
          and all(isinstance(s, str) and 5 < len(s) <= 240 for s in out))
    # A rewrite that lost a number said something else: keep the plain line.
    return [s if ok and set(re.findall(r"\d+", p)) <= set(re.findall(r"\d+", s))
            else p for s, p in zip(out if ok else plain, plain)]


def model_configured():
    """True when the nudge agent's address, id and key are all set."""
    return bool(CHAT_URL and NUDGE_AGENT and NUDGE_KEY)


def _ask_model(prompt):
    """The nudge agent's answer to one prompt, through LibreChat."""
    body = {"model": NUDGE_AGENT, "stream": False,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(
        CHAT_URL + NUDGE_PATHS[CHAT_SERVER], data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + NUDGE_KEY})
    # The URL is fixed config (env), not user input.
    # nosemgrep: python.lang.security.audit.dynamic-urllib-use-detected.dynamic-urllib-use-detected
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.load(r)["choices"][0]["message"]["content"]


def gather(now):
    """Read the household sources. Each one may fail without stopping the rest."""
    def safe(fn, default):
        try:
            return fn()
        except Exception:  # noqa: BLE001 -- a source that is down adds nothing
            return default
    world = worker.World("household")
    return (safe(lambda: ha.events(now, now + dt.timedelta(hours=48)), []),
            safe(world.forecast, []),
            safe(ha.todos, []),
            safe(worker.household_facts, []))


def for_owner(cands, owner):
    """The candidates this owner may get. One with a "for" set (from an
    add-on) goes only to those owners. The rest go to every owner."""
    return [c for c in cands if "for" not in c or owner in c["for"]]


def personal(owner, now, facts=None):
    """Candidates from this owner's own dated memories. Never shared."""
    if facts is None:
        try:
            facts = worker.personal_facts(owner)
        except Exception:  # noqa: BLE001 -- memory server down: no personal nudge
            facts = []
    return [c for c in candidates(now, [], [], [], facts)]


def _slots_left(now):
    """Planned nudges still to come today."""
    return sum(1 for h in TIMES if h > now.hour)


def own_forecast(owner):
    """The forecast at this person's own weather place, or [] if it fails."""
    try:
        return worker.World(owner).forecast()
    except Exception:  # noqa: BLE001 -- a forecast that is down adds nothing
        return []


def weather_for(owner, now, house_weather, forecast_of=own_forecast):
    """The weather things for this person: the house's, or, when they chose
    a ZIP code in the app, the ones for their own place."""
    own = store.place(owner)
    if own is None:
        return house_weather
    # The ZIP in the key: a warning for their place is not "told" because
    # the house had one with the same day and name.
    mine = candidates(now, [], forecast_of(owner), [], [])
    for c in mine:
        c["key"] = "%s|%s" % (own["zip"], c["key"])
    return mine


def run(owners, now=None, ask=None, personal_of=personal, adhoc=False,
        forecast_of=own_forecast):
    """One nudge pass for every owner. Returns how many nudges were logged.

    One nudge = one message, with up to SLOT_ITEMS things in it. An ad hoc
    pass (adhoc=True) only sends "soon" things, and keeps room for the
    planned nudges still to come today."""
    now = now or store.now()
    events, forecast, todos, facts = gather(now)
    # The weather is kept apart: a person with their own place gets theirs.
    shared = candidates(now, events, [], todos, facts)
    shared += addons.nudge_candidates(now, ask)
    house_weather = candidates(now, [], forecast, [], [])
    sent = 0
    for owner in sorted(owners):
        # Not during this person's own quiet hours: a nudge made now would
        # wait and arrive stale ("Tomorrow: ..." the next morning).
        if push.quiet_for(owner, now.hour):
            continue
        room = MAX_PER_DAY - store.count_today(owner, "nudge", now)
        if adhoc:
            room -= _slots_left(now)
        if room <= 0:
            continue
        cands = sorted(for_owner(shared, owner)
                       + weather_for(owner, now, house_weather, forecast_of)
                       + personal_of(owner, now),
                       key=lambda c: c["rank"])
        if adhoc:
            cands = [c for c in cands if c.get("soon")]
        picked = choose(cands, store.told(owner), store.mutes(owner), SLOT_ITEMS)
        if not picked:
            continue
        # Stamped with the pass's own time: the day's limit is counted
        # against that same time.
        store.log(owner, "nudge", "\n".join(word(picked, ask)), t=now)
        for c in picked:
            store.remember_told(owner, c["key"])
        sent += 1
    return sent


def due(now, last):
    """True when a nudge hour has started and `last` (ISO or None) is before it."""
    for h in TIMES:
        slot = now.replace(hour=h, minute=0, second=0, microsecond=0)
        if now >= slot and (last is None or
                            dt.datetime.fromisoformat(last) < slot):
            return True
    return False


def planned_ready(now, owners):
    """The owners whose planned nudge is due now: a nudge hour has passed
    since their own last planned pass, and they are not in their quiet hours.
    So a person whose quiet hours end at 07:00 gets the 06:00 nudge at 07:00."""
    ready = []
    for owner in sorted(owners):
        last = store.last_of("nudge-planned", owner)
        if due(now, last) and not push.quiet_for(owner, now.hour):
            ready.append(owner)
    return ready


def mark_planned(owners, now):
    """Remember that these owners had their planned pass now. A system row:
    a person's own activity never shows it."""
    for owner in owners:
        store.log("system", "nudge-planned", owner, t=now)


def adhoc_due(now, last, owners=None):
    """True when an ad hoc pass may run: after the first planned hour, while
    someone is outside their quiet hours (the household's when `owners` is
    not given), and ADHOC_MINUTES after the last one."""
    if not TIMES or now.hour < min(TIMES):
        return False
    if owners is None:
        if push.quiet(now.hour):
            return False
    elif all(push.quiet_for(owner, now.hour) for owner in owners):
        return False
    return last is None or (now - dt.datetime.fromisoformat(last)
                            >= dt.timedelta(minutes=ADHOC_MINUTES))
