"""store.py -- the inbox database (one SQLite file).

  items      what Kevin still has to read. The text goes once it is read, and
             after a week at the latest. The id stays, so that a later change
             finds what came of the item.
  switches   per person and app: is Kevin's memory on, and since when
  held       what the guard held back: when, from which app and why. No words.

Every call names the owner, and nobody else's row is ever returned.
"""
import datetime as dt
import os
import sqlite3
import threading

DB = os.environ.get("INBOX_DB", "/data/inbox.db")
KEEP_TEXT = dt.timedelta(days=7)
KEEP_HELD = dt.timedelta(days=30)

# unread = waits for Kevin; expired = nobody read it in a week; held = the
# guard stopped it.
UNREAD, EXPIRED, HELD = "unread", "expired", "held"

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
  owner TEXT NOT NULL, source TEXT NOT NULL, source_id TEXT NOT NULL,
  change TEXT NOT NULL, written_by TEXT NOT NULL, text TEXT NOT NULL,
  digest TEXT NOT NULL, sent_at TEXT NOT NULL, starts_at TEXT, ends_at TEXT,
  state TEXT NOT NULL, received_at TEXT NOT NULL,
  PRIMARY KEY (owner, source, source_id));
CREATE INDEX IF NOT EXISTS items_state ON items(state, received_at);
CREATE TABLE IF NOT EXISTS switches (
  owner TEXT NOT NULL, source TEXT NOT NULL, is_on INTEGER NOT NULL,
  started_at TEXT NOT NULL, PRIMARY KEY (owner, source));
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


def switch(owner, source, first_start):
    """(is on, started at) for this person and app. The first time, the switch
    is made: on, and started at `first_start`."""
    with _Database() as database:
        database.execute("INSERT OR IGNORE INTO switches VALUES (?,?,1,?)",
                         (owner, source, _iso(first_start)))
        row = database.execute(
            "SELECT is_on, started_at FROM switches WHERE owner=? AND source=?",
            (owner, source)).fetchone()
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
            "INSERT OR REPLACE INTO items VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (owner, item["source"], item["source_id"], item["change"],
             item["written_by"], item["text"], digest, _iso(item["sent_at"]),
             _iso(item["starts_at"]), _iso(item["ends_at"]), state, _iso(now)))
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


def forget_old(now):
    """Drop the words nobody read within a week, and old notes on held items."""
    with _Database() as database:
        database.execute("UPDATE items SET text='', state=? WHERE state=? AND received_at<?",
                         (EXPIRED, UNREAD, _iso(now - KEEP_TEXT)))
        database.execute("DELETE FROM held WHERE at<?", (_iso(now - KEEP_HELD),))
