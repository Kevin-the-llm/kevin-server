"""store.py -- the inbox database (one SQLite file).

  items      what Kevin still has to read. The text goes once it is read, and
             after a week at the latest. The id stays, so that a later change
             finds what came of the item.
  switches   per person and app: is Kevin's memory on, and since when
  made       the memories, reminders and to-dos that came of an item
  unwanted   the texts of reminders the person did not find useful
  held       what the guard held back: when, from which app and why. No words.

Every call names the owner, and nobody else's row is ever returned.
"""
import datetime as dt
import json
import os
import sqlite3
import threading

DB = os.environ.get("INBOX_DB", "/data/inbox.db")
KEEP_TEXT = dt.timedelta(days=7)
KEEP_REMINDER = dt.timedelta(days=400)
KEEP_HELD = dt.timedelta(days=30)
MOST_UNWANTED = 30          # per person; the oldest goes first

# unread = waits for Kevin; read = he is done with it; expired = nobody read it in a week; held = the
# guard stopped it.
UNREAD, READ, EXPIRED, HELD = "unread", "read", "expired", "held"
MEMORY, REMINDER, TASK = "memory", "reminder", "task"

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  owner TEXT NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL,
  change TEXT NOT NULL, written_by TEXT NOT NULL, text TEXT NOT NULL,
  digest TEXT NOT NULL, sent_at TEXT NOT NULL, starts_at TEXT, ends_at TEXT,
  state TEXT NOT NULL, received_at TEXT NOT NULL,
  tries INTEGER NOT NULL DEFAULT 0, text_ids TEXT,
  PRIMARY KEY (owner, source, source_id));
CREATE INDEX IF NOT EXISTS items_state ON items(state, received_at);
CREATE TABLE IF NOT EXISTS switches (
  owner TEXT NOT NULL, source TEXT NOT NULL, is_on INTEGER NOT NULL,
  started_at TEXT NOT NULL, PRIMARY KEY (owner, source));
CREATE TABLE IF NOT EXISTS made (
  n INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
  source TEXT NOT NULL, source_id TEXT NOT NULL, kind TEXT NOT NULL,
  ref TEXT NOT NULL, plan_day TEXT NOT NULL, plan TEXT NOT NULL,
  link TEXT);
CREATE TABLE IF NOT EXISTS reminder_texts (
  owner TEXT NOT NULL, ref TEXT NOT NULL, text TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (owner, ref));
CREATE TABLE IF NOT EXISTS unwanted (
  n INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS unwanted_owner ON unwanted(owner, n);
CREATE INDEX IF NOT EXISTS made_item ON made(owner, source, source_id);
CREATE TABLE IF NOT EXISTS held (
  n INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT NOT NULL,
  source TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS held_owner ON held(owner, n);
CREATE TABLE IF NOT EXISTS arrivals (owner TEXT NOT NULL, at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS arrivals_owner ON arrivals(owner, at);
"""

_lock = threading.Lock()


def _iso(time):
    """A time as text that sorts in time order: always UTC."""
    if time is None:
        return None
    return time.astimezone(dt.timezone.utc).isoformat(timespec="microseconds")


class _Database:
    """One connection for one piece of work: all of it is saved, or none."""

    def __enter__(self):
        _lock.acquire()
        try:
            self.connection = sqlite3.connect(DB, timeout=30)
            self.connection.row_factory = sqlite3.Row
            # Deleted words are overwritten in the file, not only unlinked.
            self.connection.execute("PRAGMA secure_delete=ON")
        except BaseException:
            _lock.release()
            raise
        return self.connection

    def __exit__(self, error_type, error, traceback):
        try:
            if error_type is None:
                self.connection.commit()
            else:
                self.connection.rollback()
            self.connection.close()
        finally:
            _lock.release()


def init():
    """Make the tables that are not there yet."""
    os.makedirs(os.path.dirname(DB) or ".", exist_ok=True)
    with _Database() as database:
        database.executescript(SCHEMA)
        columns = [row["name"] for row in database.execute("PRAGMA table_info(made)")]
        # Databases from before 0.3.62 have no links.
        if "link" not in columns:
            database.execute("ALTER TABLE made ADD COLUMN link TEXT")
        columns = [row["name"] for row in database.execute("PRAGMA table_info(items)")]
        # Databases from before 0.3.63 do not know which texts are in an item.
        if "text_ids" not in columns:
            database.execute("ALTER TABLE items ADD COLUMN text_ids TEXT")


def switch(owner, source):
    """(is on, started at) for this person and app. It is off, with no start,
    until the person turns it on."""
    with _Database() as database:
        row = database.execute(
            "SELECT is_on, started_at FROM switches WHERE owner=? AND source=?",
            (owner, source)).fetchone()
    if row is None:
        return False, None
    return bool(row["is_on"]), dt.datetime.fromisoformat(row["started_at"])


def set_switch(owner, source, is_on, now):
    """Turn Kevin's memory for one app on or off. Off deletes what he has not
    read. On starts fresh; on when it is on already changes nothing."""
    with _Database() as database:
        row = database.execute(
            "SELECT is_on FROM switches WHERE owner=? AND source=?",
            (owner, source)).fetchone()
        if row is not None and bool(row["is_on"]) == is_on:
            return
        database.execute("INSERT OR REPLACE INTO switches VALUES (?,?,?,?)",
                         (owner, source, int(is_on), _iso(now)))
        if not is_on:
            database.execute("DELETE FROM items WHERE owner=? AND source=? AND state=?",
                             (owner, source, UNREAD))


def count_arrival(owner, now, limit):
    """Counts one more item of this person's last 24 hours. False when they
    already sent `limit`."""
    day_ago = _iso(now - dt.timedelta(days=1))
    with _Database() as database:
        database.execute("DELETE FROM arrivals WHERE at<?", (day_ago,))
        sent = database.execute("SELECT COUNT(*) FROM arrivals WHERE owner=?",
                                (owner,)).fetchone()[0]
        if sent >= limit:
            return False
        database.execute("INSERT INTO arrivals VALUES (?,?)", (owner, _iso(now)))
    return True


def known_digest(owner, source, source_id):
    """The digest of the item as it came last, or None for an unknown item."""
    with _Database() as database:
        row = database.execute(
            "SELECT digest FROM items WHERE owner=? AND source=? AND source_id=?",
            (owner, source, source_id)).fetchone()
    if row is None:
        return None
    return row["digest"]


def keep(owner, item, digest, now, state=UNREAD):
    """Store the item, in place of an earlier version of it. Returns False,
    and stores nothing, when the switch was turned off a moment ago."""
    with _Database() as database:
        row = database.execute("SELECT is_on FROM switches WHERE owner=? AND source=?",
                               (owner, item["source"])).fetchone()
        if row is None or not row["is_on"]:
            return False
        database.execute(
            "INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?,0,?)",
            (owner, item["source"], item["source_id"], item["change"],
             item["written_by"], item["text"], digest, _iso(item["sent_at"]),
             _iso(item["starts_at"]), _iso(item["ends_at"]), state, _iso(now),
             json.dumps(item["text_ids"])))
    return True


def log_held(owner, source, reason, now):
    """Write down that the guard held something back, without its words."""
    with _Database() as database:
        database.execute("INSERT INTO held(owner, source, reason, at) VALUES (?,?,?,?)",
                         (owner, source, reason, _iso(now)))


def held(owner, limit=100):
    """What was held back from this person's items, newest first."""
    with _Database() as database:
        rows = database.execute(
            "SELECT source, reason, at FROM held WHERE owner=? ORDER BY n DESC LIMIT ?",
            (owner, limit)).fetchall()
    return [dict(row) for row in rows]


def unread(owner):
    """This person's items that wait for Kevin, oldest first."""
    with _Database() as database:
        rows = database.execute(
            "SELECT * FROM items WHERE owner=? AND state=? ORDER BY received_at",
            (owner, UNREAD)).fetchall()
    return [dict(row) for row in rows]


def next_unread():
    """The item to read next, of anybody, or None. Those that failed before
    come last."""
    with _Database() as database:
        row = database.execute("SELECT * FROM items WHERE state=? "
                               "ORDER BY tries, received_at LIMIT 1", (UNREAD,)).fetchone()
    if row is None:
        return None
    return dict(row)


def count_try(item):
    """Reading this item failed: let the others go first."""
    with _Database() as database:
        database.execute(
            "UPDATE items SET tries=tries+1 WHERE owner=? AND source=? AND source_id=?",
            (item["owner"], item["source"], item["source_id"]))


def is_still_unread(item):
    """True when this very version of the item still waits."""
    with _Database() as database:
        row = database.execute(
            "SELECT 1 FROM items WHERE owner=? AND source=? AND source_id=? "
            "AND received_at=? AND state=?",
            (item["owner"], item["source"], item["source_id"],
             item["received_at"], UNREAD)).fetchone()
    return row is not None


def mark_read(item):
    """Kevin is done with this version of the item: its words go now."""
    with _Database() as database:
        database.execute(
            "UPDATE items SET text='', state=? WHERE owner=? AND source=? "
            "AND source_id=? AND received_at=?",
            (READ, item["owner"], item["source"], item["source_id"], item["received_at"]))


def remember_made(item, kind, ref, link, plan_day="", plan=""):
    """Write down what came of an item, to take it back when the item changes. `link`
    opens the item."""
    with _Database() as database:
        database.execute(
            "INSERT INTO made(owner, source, source_id, kind, ref, plan_day, plan, link) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (item["owner"], item["source"], item["source_id"], kind, ref, plan_day, plan, link))


def links_to_memories(owner):
    """{name of a memory: link to the newest item that led to it}."""
    with _Database() as database:
        rows = database.execute(
            "SELECT ref, link FROM made WHERE owner=? AND kind=? AND link IS NOT NULL "
            "ORDER BY n", (owner, MEMORY)).fetchall()
    return {row["ref"]: row["link"] for row in rows}


def made_from(item):
    """What came of this item so far."""
    with _Database() as database:
        rows = database.execute(
            "SELECT * FROM made WHERE owner=? AND source=? AND source_id=?",
            (item["owner"], item["source"], item["source_id"])).fetchall()
    return [dict(row) for row in rows]


def is_made_by_another(made):
    """True when another row of `made` leads to the same memory or reminder."""
    with _Database() as database:
        row = database.execute(
            "SELECT 1 FROM made WHERE owner=? AND kind=? AND ref=? AND n<>?",
            (made["owner"], made["kind"], made["ref"], made["n"])).fetchone()
    return row is not None


def forget_made(n):
    """Drop one row of `made`, once the thing itself is gone."""
    with _Database() as database:
        database.execute("DELETE FROM made WHERE n=?", (n,))


def reminders_on(owner, plan_day):
    """This person's reminders for plans on that day."""
    return _made_on(owner, REMINDER, plan_day)


def facts_on(owner, plan_day):
    """The facts for that day that this person was asked about, whatever they
    answered. The day is "" for a fact without one."""
    return _made_on(owner, MEMORY, plan_day)


def _made_on(owner, kind, plan_day):
    """What came of this person's items for that day."""
    with _Database() as database:
        rows = database.execute(
            "SELECT * FROM made WHERE owner=? AND kind=? AND plan_day=?",
            (owner, kind, plan_day)).fetchall()
    return [dict(row) for row in rows]


def remember_text(owner, reminder_id, text, now):
    """Keep what a reminder says, for when the person finds it not useful."""
    with _Database() as database:
        database.execute("INSERT OR REPLACE INTO reminder_texts VALUES (?,?,?,?)",
                         (owner, reminder_id, text, _iso(now)))


def mark_unwanted(owner, reminder_id):
    """The person does not want reminders like this one. False when Kevin did
    not set it for them. Saying it twice counts once."""
    with _Database() as database:
        row = database.execute("SELECT text FROM reminder_texts WHERE owner=? AND ref=?",
                               (owner, reminder_id)).fetchone()
        if row is None:
            return False
        database.execute("DELETE FROM unwanted WHERE owner=? AND text=?",
                         (owner, row["text"]))
        database.execute("INSERT INTO unwanted(owner, text) VALUES (?,?)",
                         (owner, row["text"]))
        database.execute(
            "DELETE FROM unwanted WHERE owner=? AND n NOT IN "
            "(SELECT n FROM unwanted WHERE owner=? ORDER BY n DESC LIMIT ?)",
            (owner, owner, MOST_UNWANTED))
    return True


def unwanted(owner):
    """The texts of the reminders this person did not find useful."""
    with _Database() as database:
        rows = database.execute("SELECT text FROM unwanted WHERE owner=? ORDER BY n",
                                (owner,)).fetchall()
    return [row["text"] for row in rows]


def forget_old(now):
    """Drop the words nobody read within a week, and old notes and texts."""
    with _Database() as database:
        database.execute("UPDATE items SET text='', state=? WHERE state=? AND received_at<?",
                         (EXPIRED, UNREAD, _iso(now - KEEP_TEXT)))
        database.execute("DELETE FROM held WHERE at<?", (_iso(now - KEEP_HELD),))
        # A reminder is at most a year ahead.
        database.execute("DELETE FROM reminder_texts WHERE at<?", (_iso(now - KEEP_REMINDER),))
