"""The team's shared board: what was said, what was agreed, and how each Reel did.

It lives in the same database as the queue. Every expert reads the same board, which is what keeps
them on the same page.
"""

import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS meetings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    started REAL NOT NULL,
    plan TEXT,
    error TEXT
);
CREATE TABLE IF NOT EXISTS talk (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting INTEGER,
    post INTEGER,
    speaker TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ideas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    meeting INTEGER NOT NULL,
    account TEXT NOT NULL,
    idea TEXT NOT NULL,
    post INTEGER
);
CREATE TABLE IF NOT EXISTS results (
    post INTEGER PRIMARY KEY,
    checked REAL NOT NULL,
    metrics TEXT NOT NULL
);
"""


class Board:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        db.executescript(SCHEMA)

    def _run(self, query: str, *values) -> sqlite3.Cursor:
        with self.db:
            return self.db.execute(query, values)

    # --- Meetings ---

    def open_meeting(self) -> int:
        return self._run("INSERT INTO meetings (started) VALUES (?)", time.time()).lastrowid

    def say(self, speaker: str, text: str, meeting: int | None = None, post: int | None = None):
        self._run(
            "INSERT INTO talk (meeting, post, speaker, text) VALUES (?, ?, ?, ?)",
            meeting, post, speaker, text,
        )  # fmt: skip

    def agree(self, meeting: int, plan: dict) -> None:
        """Save the plan and its video ideas together, replacing the previous plan."""
        with self.db:
            for account, part in plan["accounts"].items():
                self.db.executemany(
                    "INSERT INTO ideas (meeting, account, idea) VALUES (?, ?, ?)",
                    [(meeting, account, json.dumps(idea)) for idea in part["videos"]],
                )
            self.db.execute(
                "UPDATE meetings SET plan = ? WHERE id = ?", (json.dumps(plan), meeting)
            )

    def fail(self, meeting: int, error: str) -> None:
        self._run("UPDATE meetings SET error = ? WHERE id = ?", error, meeting)

    def last_meeting(self, agreed: bool = False) -> sqlite3.Row | None:
        where = "WHERE plan IS NOT NULL" if agreed else ""
        return self._run(f"SELECT * FROM meetings {where} ORDER BY id DESC LIMIT 1").fetchone()

    def plan(self) -> dict:
        meeting = self.last_meeting(agreed=True)
        return json.loads(meeting["plan"]) if meeting else {}

    def talk(self, meeting: int | None = None, post: int | None = None) -> list[sqlite3.Row]:
        return self._run(
            "SELECT * FROM talk WHERE meeting IS ? AND post IS ? ORDER BY id", meeting, post
        ).fetchall()

    # --- Video ideas ---

    def next_idea(self, account: str) -> tuple[int, dict] | None:
        """The current plan's next unused idea for an account."""
        meeting = self.last_meeting(agreed=True)
        if not meeting:
            return None
        row = self._run(
            "SELECT * FROM ideas WHERE meeting = ? AND account = ? AND post IS NULL"
            " ORDER BY id LIMIT 1",
            meeting["id"],
            account,
        ).fetchone()
        return (row["id"], json.loads(row["idea"])) if row else None

    def use_idea(self, idea: int, post: int) -> None:
        self._run("UPDATE ideas SET post = ? WHERE id = ?", post, idea)

    # --- Results ---

    def results(self) -> dict[int, dict]:
        """The latest numbers for each post, by post ID."""
        rows = self._run("SELECT * FROM results").fetchall()
        return {r["post"]: {"checked": r["checked"], **json.loads(r["metrics"])} for r in rows}

    def save_result(self, post: int, metrics: dict) -> None:
        """Note a check. An empty answer keeps the numbers from the check before it."""
        self._run(
            "INSERT INTO results (post, checked, metrics) VALUES (?, ?, ?)"
            " ON CONFLICT (post) DO UPDATE SET checked = excluded.checked,"
            " metrics = CASE excluded.metrics WHEN '{}' THEN metrics ELSE excluded.metrics END",
            post, time.time(), json.dumps(metrics),
        )  # fmt: skip
