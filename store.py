"""SQLite storage layer for job-alert-bot.

Tracks seen jobs (dedup + scoring state), per-source poll timestamps, and the
SerpAPI daily call budget. Path comes from env JOBBOT_DB (default ./seen.db).
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    company TEXT,
    location TEXT,
    salary TEXT,
    url TEXT,
    posted_at TEXT,
    first_seen TEXT NOT NULL,
    score INTEGER NOT NULL,
    veteran_pref INTEGER NOT NULL DEFAULT 0,
    notified INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS source_calls (
    source TEXT NOT NULL,
    date TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (source, date)
);

CREATE TABLE IF NOT EXISTS source_runs (
    source TEXT PRIMARY KEY,
    last_run TEXT NOT NULL
);
"""


@dataclass
class JobRecord:
    """A normalized job posting, as produced by each source module."""

    source: str
    external_id: str  # canonical per-source job id, or URL fallback
    title: str
    company: str
    location: str
    salary: str
    url: str
    posted_at: str  # ISO-8601 string, best effort
    veteran_pref: bool = False
    description: str = ""
    metro: str = ""
    score: int = field(default=0)

    def make_id(self) -> str:
        """sha1 of source + canonical job id (falls back to URL if no id)."""
        basis = self.external_id or self.url
        raw = f"{self.source}:{basis}"
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()


class Store:
    """Thin wrapper around the sqlite3 connection used by the bot."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # -- jobs -----------------------------------------------------------

    def job_exists(self, job_id: str) -> bool:
        cur = self.conn.execute("SELECT 1 FROM jobs WHERE id = ?", (job_id,))
        return cur.fetchone() is not None

    def insert_job(self, job_id: str, job: JobRecord) -> None:
        self.conn.execute(
            """
            INSERT OR IGNORE INTO jobs
                (id, source, title, company, location, salary, url,
                 posted_at, first_seen, score, veteran_pref, notified)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
            """,
            (
                job_id,
                job.source,
                job.title,
                job.company,
                job.location,
                job.salary,
                job.url,
                job.posted_at,
                _now_iso(),
                job.score,
                1 if job.veteran_pref else 0,
            ),
        )
        self.conn.commit()

    def unnotified_above_threshold(self, threshold: int) -> list[sqlite3.Row]:
        cur = self.conn.execute(
            """
            SELECT * FROM jobs
            WHERE notified = 0 AND score >= ?
            ORDER BY score DESC
            """,
            (threshold,),
        )
        return cur.fetchall()

    def mark_notified(self, job_ids: list[str]) -> None:
        if not job_ids:
            return
        self.conn.executemany(
            "UPDATE jobs SET notified = 1 WHERE id = ?",
            [(jid,) for jid in job_ids],
        )
        self.conn.commit()

    # -- source_calls (SerpAPI daily budget) -----------------------------

    def get_call_count(self, source: str, date: str) -> int:
        cur = self.conn.execute(
            "SELECT count FROM source_calls WHERE source = ? AND date = ?",
            (source, date),
        )
        row = cur.fetchone()
        return row["count"] if row else 0

    def increment_call_count(self, source: str, date: str) -> None:
        self.conn.execute(
            """
            INSERT INTO source_calls (source, date, count)
            VALUES (?, ?, 1)
            ON CONFLICT(source, date) DO UPDATE SET count = count + 1
            """,
            (source, date),
        )
        self.conn.commit()

    def reset_budget(self, source: Optional[str] = None) -> None:
        if source:
            self.conn.execute("DELETE FROM source_calls WHERE source = ?", (source,))
        else:
            self.conn.execute("DELETE FROM source_calls")
        self.conn.commit()

    # -- source_runs (per-source poll interval tracking) -----------------

    def get_last_run(self, source: str) -> Optional[datetime]:
        cur = self.conn.execute(
            "SELECT last_run FROM source_runs WHERE source = ?", (source,)
        )
        row = cur.fetchone()
        if not row:
            return None
        return datetime.fromisoformat(row["last_run"])

    def set_last_run(self, source: str, when: Optional[datetime] = None) -> None:
        ts = (when or datetime.now(timezone.utc)).isoformat()
        self.conn.execute(
            """
            INSERT INTO source_runs (source, last_run)
            VALUES (?, ?)
            ON CONFLICT(source) DO UPDATE SET last_run = excluded.last_run
            """,
            (source, ts),
        )
        self.conn.commit()


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()
