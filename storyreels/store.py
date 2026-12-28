"""The queue: every video, its state, and which posting slot it filled."""

import sqlite3
import time
from pathlib import Path

# review -> approved -> publishing -> published, or rejected / failed along the way.
STATES = ("review", "approved", "publishing", "published", "rejected", "failed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account TEXT NOT NULL,
    format TEXT NOT NULL,
    title TEXT NOT NULL,
    story TEXT NOT NULL,
    video TEXT NOT NULL,
    status TEXT NOT NULL,
    slot TEXT,
    container_id TEXT,
    media_id TEXT,
    link TEXT,
    error TEXT,
    created REAL NOT NULL,
    updated REAL NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS one_post_per_slot ON posts (account, slot);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def add(self, account: str, story, video: Path, status: str) -> int:
        now = time.time()
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO posts (account, format, title, story, video, status, created, updated)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (account, story.format, story.title, story.to_json(), str(video), status, now, now),
            )
        return cursor.lastrowid

    def get(self, post_id: int) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM posts WHERE id = ?", (post_id,)).fetchone()

    def posts(self, account: str | None = None, *states: str) -> list[sqlite3.Row]:
        query, values = "SELECT * FROM posts WHERE 1", []
        if account:
            query += " AND account = ?"
            values.append(account)
        if states:
            query += f" AND status IN ({', '.join('?' * len(states))})"
            values += states
        return self.db.execute(query + " ORDER BY id", values).fetchall()

    def update(self, post_id: int, **values) -> None:
        values["updated"] = time.time()
        columns = ", ".join(f"{name} = ?" for name in values)
        with self.db:
            self.db.execute(f"UPDATE posts SET {columns} WHERE id = ?", (*values.values(), post_id))

    def move(self, post_id: int, source: str, target: str) -> bool:
        """Change state only if it is still `source`, so two runs cannot both act on a post."""
        with self.db:
            cursor = self.db.execute(
                "UPDATE posts SET status = ?, updated = ? WHERE id = ? AND status = ?",
                (target, time.time(), post_id, source),
            )
        return cursor.rowcount == 1

    def revise(self, post_id: int, story, video: Path) -> bool:
        """Swap in an edited video for review. False if the post is already going out."""
        with self.db:
            cursor = self.db.execute(
                "UPDATE posts SET title = ?, story = ?, video = ?, status = 'review', error = NULL,"
                " updated = ? WHERE id = ? AND status NOT IN ('publishing', 'published')",
                (story.title, story.to_json(), str(video), time.time(), post_id),
            )
        return cursor.rowcount == 1

    def claim(self, post_id: int, slot: str | None) -> bool:
        """Take an approved post for publishing. False if it or its slot is already taken."""
        try:
            with self.db:
                cursor = self.db.execute(
                    "UPDATE posts SET status = 'publishing', slot = ?, container_id = NULL,"
                    " error = NULL, updated = ? WHERE id = ? AND status = 'approved'",
                    (slot, time.time(), post_id),
                )
        except sqlite3.IntegrityError:
            return False
        return cursor.rowcount == 1

    def slot_used(self, account: str, slot: str) -> bool:
        query = "SELECT 1 FROM posts WHERE account = ? AND slot = ?"
        return self.db.execute(query, (account, slot)).fetchone() is not None

    def slots_used(self, account: str, day: str) -> int:
        query = "SELECT COUNT(*) FROM posts WHERE account = ? AND slot LIKE ?"
        return self.db.execute(query, (account, f"{day}%")).fetchone()[0]

    def titles(self, limit: int = 60) -> list[str]:
        """Recent titles on every account, so no two accounts tell the same story."""
        rows = self.db.execute("SELECT title FROM posts ORDER BY id DESC LIMIT ?", (limit,))
        return [row["title"] for row in rows]
