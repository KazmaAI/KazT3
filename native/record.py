"""The KazT3 record: one local SQLite file holding every step of every run.

Only the helper writes it. Any agent or person may read it, with this module or with any
SQLite tool, to report on the work or to take over a run.

  events  append-only story: who did what, when, with the full text in `data` (JSON)
  runs    the current state of each run, one row per run (JSON), used to continue it
  batches the same for each batch of verified work on its way into the project
  flakes  every CI check that failed on a batch, and whether it passed when it ran again

A step's events and the state they lead to are written in one transaction, so the story and
the state can never disagree, even if the process dies in between.
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

KINDS = frozenset("start sent worker received gate verdict repair decision parked hold verified superseded "
                  "failed limit paused continued mode note clean scout "
                  "batch left_out published ci ejected merged closed".split())
SCHEMA_VERSION = 2
SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY,
  time TEXT NOT NULL,      -- UTC, ISO 8601
  task TEXT, rev TEXT, run TEXT,
  actor TEXT NOT NULL,     -- helper, orchestrator, build, check, audit, scout, owner
  kind TEXT NOT NULL,
  summary TEXT NOT NULL,   -- one readable line
  data TEXT NOT NULL       -- JSON object with everything else
);
CREATE INDEX IF NOT EXISTS events_by_task ON events (task, id);
CREATE TABLE IF NOT EXISTS runs (
  run TEXT PRIMARY KEY,
  task TEXT NOT NULL, rev TEXT NOT NULL,
  stage TEXT NOT NULL,
  state TEXT NOT NULL,     -- JSON object
  updated TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_by_task ON runs (task);
CREATE TABLE IF NOT EXISTS batches (
  batch TEXT PRIMARY KEY,
  stage TEXT NOT NULL,     -- proposed, published, merged, closed, replaced
  state TEXT NOT NULL,     -- JSON object
  updated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS flakes (
  name TEXT NOT NULL,      -- the CI check
  batch TEXT NOT NULL,
  head TEXT NOT NULL,      -- the commit it failed on
  time TEXT NOT NULL,
  outcome TEXT NOT NULL,   -- pending, flaky (passed when run again), failed
  UNIQUE (name, batch, head)
);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
  BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
  BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
"""


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def age(stamp):
    """Seconds since a stored time."""
    return (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds()


def local_time(stamp):
    """A stored time as the reader's own clock shows it."""
    return datetime.fromisoformat(stamp).astimezone().strftime("%Y-%m-%d %H:%M")


def day_start(date):
    """The stored form of midnight, local time, on a YYYY-MM-DD date. Raises ValueError if it is not one."""
    return datetime.strptime(date, "%Y-%m-%d").astimezone().astimezone(timezone.utc).isoformat(timespec="milliseconds")


def event(kind, actor, summary, *, task=None, rev=None, run=None, data=None):
    if kind not in KINDS:
        raise ValueError(f"Unknown event kind {kind!r}")
    return {"kind": kind, "actor": actor, "summary": summary, "task": task, "rev": rev, "run": run, "data": data or {}}


class Record:
    """Use as a context manager. Transactions are short; other processes wait for them."""

    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Autocommit mode: write() opens its own transactions, reads need none.
        self.db = sqlite3.connect(path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        try:
            self._prepare()
        except BaseException:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    def _prepare(self):
        # SQLite does not wait for a lock while switching to WAL, so two first users could collide.
        for attempt in range(50):
            try:
                if self.db.execute("PRAGMA journal_mode").fetchone()[0] != "wal":
                    self.db.execute("PRAGMA journal_mode=WAL")
                break
            except sqlite3.OperationalError:
                if attempt == 49:
                    raise
                time.sleep(0.1)
        version = self.db.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise sqlite3.DatabaseError("it was written by a newer version of this tool")
        if version < SCHEMA_VERSION:
            self.db.executescript(SCHEMA + f"PRAGMA user_version={SCHEMA_VERSION};")

    # ------------------------------------------------------------ writing

    def write(self, events, state=None, *, batch=None, flakes=()):
        """Append events and, if given, save the state of the run or batch they belong to, and what
        became of failed checks ({name, batch, head, outcome}). All or nothing."""
        stamp = now()
        rows = [(stamp, e["task"], e["rev"], e["run"], e["actor"], e["kind"], e["summary"],
                 json.dumps(e["data"], ensure_ascii=False)) for e in events]
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.executemany("INSERT INTO events (time, task, rev, run, actor, kind, summary, data) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
            if state is not None:
                self.db.execute(
                    "INSERT INTO runs (run, task, rev, stage, state, updated) VALUES (?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (run) DO UPDATE SET stage = excluded.stage, state = excluded.state, "
                    "updated = excluded.updated",
                    (state["run"], state["task"]["id"], state["task"]["rev"], state["stage"],
                     json.dumps(state, ensure_ascii=False), stamp))
            if batch is not None:
                self.db.execute(
                    "INSERT INTO batches (batch, stage, state, updated) VALUES (?, ?, ?, ?) ON CONFLICT (batch) "
                    "DO UPDATE SET stage = excluded.stage, state = excluded.state, updated = excluded.updated",
                    (batch["batch"], batch["stage"], json.dumps(batch, ensure_ascii=False), stamp))
            self.db.executemany(
                "INSERT INTO flakes (name, batch, head, time, outcome) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (name, batch, head) DO UPDATE SET outcome = excluded.outcome",
                [(f["name"], f["batch"], f["head"], stamp, f["outcome"]) for f in flakes])
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    # ------------------------------------------------------------ reading

    def run(self, run_id):
        """The saved state of one run, or None."""
        row = self.db.execute("SELECT state FROM runs WHERE run = ?", (run_id,)).fetchone()
        return json.loads(row["state"]) if row else None

    def runs(self, task=None):
        """Saved states, oldest run first."""
        where, values = ("WHERE task = ?", (task,)) if task else ("", ())
        rows = self.db.execute(f"SELECT state FROM runs {where} ORDER BY rowid", values)
        return [json.loads(row["state"]) for row in rows]

    def batch(self, batch_id):
        """The saved state of one batch, or None."""
        row = self.db.execute("SELECT state FROM batches WHERE batch = ?", (batch_id,)).fetchone()
        return json.loads(row["state"]) if row else None

    def batches(self, *stages):
        """Saved batches, oldest first, only those in the given stages if any are named."""
        where = f"WHERE stage IN ({', '.join('?' * len(stages))})" if stages else ""
        rows = self.db.execute(f"SELECT state FROM batches {where} ORDER BY rowid", stages)
        return [json.loads(row["state"]) for row in rows]

    def flakes(self, *, since=None, batch=None):
        """Failed checks, oldest first."""
        rows = self.db.execute("SELECT * FROM flakes WHERE time >= ? AND (batch = ? OR ? IS NULL) ORDER BY rowid",
                               (since or "", batch, batch))
        return [dict(row) for row in rows]

    def events(self, *, task=None, since=None, kinds=(), newest=None):
        """Events in the order they happened, `data` decoded. `newest` keeps only that many, the latest."""
        where, values = ["1"], []
        for clause, value in (("task = ?", task), ("time >= ?", since)):
            if value is not None:
                where.append(clause)
                values.append(value)
        if kinds:
            where.append(f"kind IN ({', '.join('?' * len(kinds))})")
            values.extend(kinds)
        rows = self.db.execute(f"SELECT * FROM events WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
                               [*values, -1 if newest is None else newest]).fetchall()
        return [{**dict(row), "data": json.loads(row["data"])} for row in reversed(rows)]
