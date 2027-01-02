"""store.py -- the errand database (one SQLite file).

Four tables:
  errands     what to do, for whom, and what it saw last time
  approvals   questions for a person ("may I read example.com?")
  sites       hosts a person approved, per owner
  activity    the audit trail: every create, look, decision, fire and push

Nothing here decides anything. Rules live in spec.py and guard.py.
"""
import datetime as dt
import json
import os
import secrets
import sqlite3
import threading
import uuid

DB = os.environ.get("ERRAND_DB", "/data/errands.db")
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS errands (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL,
  params TEXT NOT NULL, every INTEGER NOT NULL, until TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', state TEXT NOT NULL,
  created TEXT NOT NULL, next_run TEXT NOT NULL,
  last_run TEXT, last_result TEXT, memo TEXT);
CREATE INDEX IF NOT EXISTS errands_owner ON errands(owner, state);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, errand TEXT NOT NULL,
  host TEXT NOT NULL, question TEXT NOT NULL, state TEXT NOT NULL,
  created TEXT NOT NULL, decided TEXT);
CREATE TABLE IF NOT EXISTS sites (
  owner TEXT NOT NULL, host TEXT NOT NULL, PRIMARY KEY (owner, host));
CREATE TABLE IF NOT EXISTS activity (
  n INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, owner TEXT NOT NULL,
  errand TEXT, what TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
  pushed INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS activity_owner ON activity(owner, n);
CREATE TABLE IF NOT EXISTS told (
  owner TEXT NOT NULL, key TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (owner, key));
CREATE TABLE IF NOT EXISTS mutes (
  owner TEXT NOT NULL, word TEXT NOT NULL, PRIMARY KEY (owner, word));
CREATE TABLE IF NOT EXISTS quiet (
  owner TEXT PRIMARY KEY, from_hour INTEGER NOT NULL, to_hour INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS voice_choice (
  account TEXT PRIMARY KEY, voice TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, kind TEXT NOT NULL,
  content TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL,
  changed TEXT NOT NULL, expires TEXT NOT NULL, result TEXT);
CREATE INDEX IF NOT EXISTS proposals_owner ON proposals(owner, state);
CREATE TABLE IF NOT EXISTS found_tasks (
  id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, day TEXT,
  source TEXT NOT NULL, state TEXT NOT NULL, created TEXT NOT NULL,
  source_id TEXT, link TEXT);
CREATE INDEX IF NOT EXISTS found_tasks_owner ON found_tasks(owner, created);
CREATE TABLE IF NOT EXISTS places (
  owner TEXT PRIMARY KEY, zip TEXT NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL);
"""

# live = the worker looks at it; waiting = it needs a person's yes first.
LIVE, WAITING, DONE, CANCELLED, EXPIRED, REFUSED = (
    "live", "waiting", "done", "cancelled", "expired", "refused")


def now():
    return dt.datetime.now().astimezone()


def iso(t):
    return t.isoformat(timespec="seconds")


def _db():
    c = sqlite3.connect(DB, timeout=30, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=30000")
    return c


def init():
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    with _lock, _db() as c:
        c.executescript(SCHEMA)
        _add_new_columns(c)


def _add_new_columns(c):
    """found_tasks had no source_id before 0.3.49, and no link before 0.3.62."""
    columns = [row["name"] for row in c.execute("PRAGMA table_info(found_tasks)")]
    if "source_id" not in columns:
        c.execute("ALTER TABLE found_tasks ADD COLUMN source_id TEXT")
    if "link" not in columns:
        c.execute("ALTER TABLE found_tasks ADD COLUMN link TEXT")


OWNER_TABLES = ("errands", "approvals", "sites", "activity", "told", "mutes",
                "quiet", "places", "proposals", "found_tasks")


def move_owner_keys(moves):
    """Rename owners in every table: {old key: new key}. Returns the rows
    changed. Safe to run at every start: once moved, nothing matches.

    OR IGNORE: where the new key already has the same row (a site approved
    twice), the old row stays behind, where no account can reach it.
    """
    changed = 0
    with _lock, _db() as c:
        for old_key, new_key in sorted(moves.items()):
            for table in OWNER_TABLES:
                cursor = c.execute(
                    "UPDATE OR IGNORE %s SET owner = ? WHERE owner = ?" % table,
                    (new_key, old_key))
                changed += cursor.rowcount
            cursor = c.execute(
                "UPDATE OR IGNORE voice_choice SET account = ? WHERE account = ?",
                (new_key, old_key))
            changed += cursor.rowcount
    return changed


def _errand(row):
    e = dict(row)
    e["params"] = json.loads(e["params"])
    e["memo"] = json.loads(e["memo"]) if e["memo"] else None
    return e


def log(owner, what, detail="", errand=None, t=None):
    """`t`: when it happened, for a caller that works with a given time."""
    with _lock, _db() as c:
        c.execute("INSERT INTO activity(at, owner, errand, what, detail) "
                  "VALUES (?,?,?,?,?)", (iso(t or now()), owner, errand, what, detail))


def add(owner, e, state=LIVE, first_run=None):
    """Keeps an errand. Without `first_run`, a reminder runs at its time and
    anything else at once."""
    eid = "e" + secrets.token_hex(5)
    t = now()
    first = e["params"]["at"] if e["kind"] == "remind" else iso(t)
    if first_run is not None:
        first = iso(first_run)
    with _lock, _db() as c:
        c.execute(
            "INSERT INTO errands(id, owner, kind, params, every, until, note, "
            "state, created, next_run) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (eid, owner, e["kind"], json.dumps(e["params"]), e["every"],
             e["until"], e["note"], state, iso(t), first))
    return eid


def get(eid):
    with _lock, _db() as c:
        row = c.execute("SELECT * FROM errands WHERE id=?", (eid,)).fetchone()
    return _errand(row) if row else None


def of(owner, states=(LIVE, WAITING)):
    q = "SELECT * FROM errands WHERE owner=? AND state IN (%s) ORDER BY created" % (
        ",".join("?" * len(states)))
    with _lock, _db() as c:
        # Only "?" placeholders are formatted in; every value is bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        return [_errand(r) for r in c.execute(q, (owner,) + tuple(states))]


def people_with_reminders():
    """Everybody who has a reminder that still has to ring."""
    with _lock, _db() as c:
        rows = c.execute("SELECT DISTINCT owner FROM errands "
                         "WHERE kind='remind' AND state=?", (LIVE,)).fetchall()
    return {row["owner"] for row in rows}


def count_live(owner, by_kevin=False):
    """How many errands run that the person asked for, or with `by_kevin`,
    that Kevin set from what he read."""
    count = 0
    for errand in of(owner):
        if ("source" in errand["params"]) == by_kevin:
            count += 1
    return count


def set_state(eid, state):
    with _lock, _db() as c:
        c.execute("UPDATE errands SET state=? WHERE id=?", (state, eid))


def due(t=None, routines=False):
    """The errands to look at now, or the routines, which have their own loop."""
    t = iso(t or now())
    with _lock, _db() as c:
        return [_errand(r) for r in c.execute(
            "SELECT * FROM errands WHERE state=? AND next_run<=? "
            "AND (kind='routine')=? ORDER BY next_run", (LIVE, t, routines))]


def ran(eid, result, memo, next_run, state=None):
    with _lock, _db() as c:
        c.execute("UPDATE errands SET last_run=?, last_result=?, memo=?, "
                  "next_run=?, state=COALESCE(?, state) WHERE id=?",
                  (iso(now()), result, json.dumps(memo) if memo is not None
                   else None, iso(next_run), state, eid))


# --- approvals ---------------------------------------------------------------

def approved_sites(owner):
    with _lock, _db() as c:
        return frozenset(r["host"] for r in c.execute(
            "SELECT host FROM sites WHERE owner=?", (owner,)))


def ask(owner, errand, host, question):
    aid = "a" + secrets.token_hex(5)
    with _lock, _db() as c:
        c.execute("INSERT INTO approvals VALUES (?,?,?,?,?,?,?,NULL)",
                  (aid, owner, errand, host, question, "open", iso(now())))
    return aid


def approvals(owner, state="open"):
    with _lock, _db() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM approvals WHERE owner=? AND state=? ORDER BY created",
            (owner, state))]


def answer(owner, aid, yes):
    """Record a person's answer. Returns the approval, or None if it is not
    this owner's open question."""
    with _lock, _db() as c:
        row = c.execute("SELECT * FROM approvals WHERE id=? AND owner=? AND "
                        "state='open'", (aid, owner)).fetchone()
        if not row:
            return None
        c.execute("UPDATE approvals SET state=?, decided=? WHERE id=?",
                  ("yes" if yes else "no", iso(now()), aid))
        if yes:
            c.execute("INSERT OR IGNORE INTO sites VALUES (?,?)",
                      (owner, row["host"]))
        c.execute("UPDATE errands SET state=? WHERE id=? AND state=?",
                  (LIVE if yes else REFUSED, row["errand"], WAITING))
    return dict(row)


# --- activity ----------------------------------------------------------------

def activity(owner, limit=100):
    with _lock, _db() as c:
        return [dict(r) for r in c.execute(
            "SELECT n, at, errand, what, detail FROM activity WHERE owner=? "
            "ORDER BY n DESC LIMIT ?", (owner, limit))]


def details_since(owner, what, since):
    """The details of this owner's newer rows of one kind."""
    with _lock, _db() as c:
        rows = c.execute("SELECT detail FROM activity WHERE owner=? AND what=? "
                         "AND at>=?", (owner, what, iso(since))).fetchall()
    return [row["detail"] for row in rows]


def activity_row(owner, n):
    with _lock, _db() as c:
        row = c.execute("SELECT n, at, errand, what, detail FROM activity "
                        "WHERE owner=? AND n=?", (owner, n)).fetchone()
    return dict(row) if row else None


def added_todo_row(owner, task_id):
    """The row of a to-do that Kevin added for this owner and that is not undone,
    or None."""
    with _lock, _db() as c:
        row = c.execute("SELECT n, at, errand, what, detail FROM activity "
                        "WHERE owner=? AND errand=? AND what='todo-added'",
                        (owner, task_id)).fetchone()
    return dict(row) if row else None


def relabel(n, what):
    with _lock, _db() as c:
        c.execute("UPDATE activity SET what=? WHERE n=?", (what, n))


def unpushed(what=("fired",)):
    q = "SELECT * FROM activity WHERE pushed=0 AND what IN (%s) ORDER BY n" % (
        ",".join("?" * len(what)))
    with _lock, _db() as c:
        # Only "?" placeholders are formatted in; every value is bound.
        # nosemgrep: python.sqlalchemy.security.sqlalchemy-execute-raw-query.sqlalchemy-execute-raw-query
        return [dict(r) for r in c.execute(q, tuple(what))]


def mark_pushed(n):
    with _lock, _db() as c:
        c.execute("UPDATE activity SET pushed=1 WHERE n=?", (n,))


def last_beat():
    with _lock, _db() as c:
        row = c.execute("SELECT at FROM activity WHERE what='worker-beat' "
                        "ORDER BY n DESC LIMIT 1").fetchone()
    return row["at"] if row else None


def counts():
    """Totals for the dashboard: errands per state, activity rows per kind.
    No owner and no text: only how many."""
    with _lock, _db() as c:
        states = {r[0]: r[1] for r in c.execute(
            "SELECT state, COUNT(*) FROM errands GROUP BY state")}
        kinds = {r[0]: r[1] for r in c.execute(
            "SELECT what, COUNT(*) FROM activity WHERE what != 'worker-beat' "
            "GROUP BY what")}
        waiting = c.execute("SELECT COUNT(*) FROM approvals WHERE "
                            "state='open'").fetchone()[0]
    return states, kinds, waiting


# --- nudges --------------------------------------------------------------------

def told(owner):
    with _lock, _db() as c:
        return frozenset(r["key"] for r in c.execute(
            "SELECT key FROM told WHERE owner=?", (owner,)))


def remember_told(owner, key):
    with _lock, _db() as c:
        c.execute("INSERT OR IGNORE INTO told VALUES (?,?,?)",
                  (owner, key, iso(now())))


def mutes(owner):
    with _lock, _db() as c:
        return frozenset(r["word"] for r in c.execute(
            "SELECT word FROM mutes WHERE owner=?", (owner,)))


def mute(owner, word):
    with _lock, _db() as c:
        c.execute("INSERT OR IGNORE INTO mutes VALUES (?,?)",
                  (owner, word.strip().lower()))


def unmute(owner, word):
    with _lock, _db() as c:
        c.execute("DELETE FROM mutes WHERE owner=? AND word=?",
                  (owner, word.strip().lower()))


def quiet_hours(owner):
    """(from_hour, to_hour) this person chose, or None for the household's."""
    with _lock, _db() as c:
        row = c.execute("SELECT from_hour, to_hour FROM quiet WHERE owner=?",
                        (owner,)).fetchone()
    return (row["from_hour"], row["to_hour"]) if row else None


def set_quiet_hours(owner, from_hour, to_hour):
    with _lock, _db() as c:
        c.execute("INSERT OR REPLACE INTO quiet VALUES (?,?,?)",
                  (owner, from_hour, to_hour))


def clear_quiet_hours(owner):
    """Back to the household's quiet hours."""
    with _lock, _db() as c:
        c.execute("DELETE FROM quiet WHERE owner=?", (owner,))


def chosen_voice(account):
    """The voice this account picked for Kevin, or None."""
    with _lock, _db() as c:
        row = c.execute("SELECT voice FROM voice_choice WHERE account=?",
                        (account,)).fetchone()
    return row["voice"] if row else None


def choose_voice(account, voice_id):
    with _lock, _db() as c:
        c.execute("INSERT OR REPLACE INTO voice_choice VALUES (?,?)",
                  (account, voice_id))


def place(owner):
    """{"zip", "lat", "lon"} this person chose for their weather, or None."""
    with _lock, _db() as c:
        row = c.execute("SELECT zip, lat, lon FROM places WHERE owner=?",
                        (owner,)).fetchone()
    return dict(row) if row else None


def set_place(owner, zip_code, lat, lon):
    with _lock, _db() as c:
        c.execute("INSERT OR REPLACE INTO places VALUES (?,?,?,?)",
                  (owner, zip_code, lat, lon))


def clear_place(owner):
    """Back to the house's place."""
    with _lock, _db() as c:
        c.execute("DELETE FROM places WHERE owner=?", (owner,))


def count_today(owner, what, t=None):
    day = (t or now()).date().isoformat()
    with _lock, _db() as c:
        return c.execute("SELECT COUNT(*) FROM activity WHERE owner=? AND "
                         "what=? AND at LIKE ?", (owner, what, day + "%")
                         ).fetchone()[0]


def last_of(what, detail=None):
    """When the newest row of `what` was logged (and with `detail`, if given)."""
    with _lock, _db() as c:
        if detail is None:
            row = c.execute("SELECT at FROM activity WHERE what=? ORDER BY n DESC "
                            "LIMIT 1", (what,)).fetchone()
        else:
            row = c.execute("SELECT at FROM activity WHERE what=? AND detail=? "
                            "ORDER BY n DESC LIMIT 1", (what, detail)).fetchone()
    return row["at"] if row else None


# --- proposals (proposals.py) --------------------------------------------------

PROPOSAL_OPEN = "open"
PROPOSAL_DAYS_KEPT = 30


def add_proposal(owner, kind, content, expires):
    """Keeps one thing Kevin wants to do. The id is a uuid, because the app
    uses it as the id of the new event and as the key of a send."""
    proposal_id = str(uuid.uuid4())
    t = iso(now())
    with _lock, _db() as c:
        c.execute("DELETE FROM proposals WHERE created < ?",
                  (iso(now() - dt.timedelta(days=PROPOSAL_DAYS_KEPT)),))
        c.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,?,?,NULL)",
                  (proposal_id, owner, kind, json.dumps(content), PROPOSAL_OPEN,
                   t, t, iso(expires)))
    return proposal_id


def _proposal(row):
    found = dict(row)
    found["content"] = json.loads(found["content"])
    found["result"] = json.loads(found["result"]) if found["result"] else None
    is_over = dt.datetime.fromisoformat(found["expires"]) <= now()
    if found["state"] == PROPOSAL_OPEN and is_over:
        found["state"] = "expired"
    return found


def proposal(owner, proposal_id):
    with _lock, _db() as c:
        row = c.execute("SELECT * FROM proposals WHERE id=? AND owner=?",
                        (proposal_id, owner)).fetchone()
    return _proposal(row) if row else None


def open_proposals(owner):
    """What still waits for this person, oldest first."""
    with _lock, _db() as c:
        rows = c.execute("SELECT * FROM proposals WHERE owner=? AND state=? "
                         "ORDER BY created", (owner, PROPOSAL_OPEN)).fetchall()
    found = [_proposal(row) for row in rows]
    return [p for p in found if p["state"] == PROPOSAL_OPEN]


def move_proposal(owner, seen, state, result=None):
    """Changes the state, unless it changed since `seen` was read. -> True when
    it did. Without a result, the old one stays."""
    kept = seen["result"] if result is None else result
    with _lock, _db() as c:
        cursor = c.execute(
            "UPDATE proposals SET state=?, changed=?, result=? "
            "WHERE id=? AND owner=? AND state=? AND changed=?",
            (state, now().isoformat(), json.dumps(kept) if kept else None,
             seen["id"], owner, seen["state"], seen["changed"]))
    return cursor.rowcount == 1


# --- found tasks (found_tasks.py) ----------------------------------------------

FOUND_TASK_DAYS_KEPT = 30


def new_found_task(title, day, source, state, source_id=None, link=None):
    """A to-do that Kevin found, not stored yet. `source_id` is the app's own id
    for what he found it in, and `link` opens that."""
    return {"id": str(uuid.uuid4()), "title": title, "day": day, "source": source,
            "state": state, "created": iso(now()), "source_id": source_id, "link": link}


def keep_found_task(owner, found):
    """Stores a to-do of this person, and drops everybody's old ones."""
    with _lock, _db() as c:
        c.execute("DELETE FROM found_tasks WHERE created < ?",
                  (iso(now() - dt.timedelta(days=FOUND_TASK_DAYS_KEPT)),))
        c.execute("INSERT INTO found_tasks VALUES (?,?,?,?,?,?,?,?,?)",
                  (found["id"], owner, found["title"], found["day"], found["source"],
                   found["state"], found["created"], found["source_id"],
                   found["link"]))


def found_tasks(owner, since, states):
    """This person's found to-dos in one of the states, oldest first."""
    with _lock, _db() as c:
        rows = c.execute("SELECT * FROM found_tasks WHERE owner=? AND created>=? "
                         "ORDER BY created", (owner, iso(since))).fetchall()
    return [dict(row) for row in rows if row["state"] in states]


def move_found_task(owner, found_id, old_state, new_state):
    """Changes the state. False when it is not in `old_state` any more."""
    with _lock, _db() as c:
        cursor = c.execute(
            "UPDATE found_tasks SET state=? WHERE id=? AND owner=? AND state=?",
            (new_state, found_id, owner, old_state))
    return cursor.rowcount == 1
