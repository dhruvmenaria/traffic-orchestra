"""SQLite job store (stdlib sqlite3, WAL). Shared by the API process and the worker process."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    status TEXT NOT NULL,          -- uploaded | queued | processing | completed | failed | cancelled | interrupted
    task TEXT,                     -- full | reanalyse | rerender
    stage TEXT,                    -- normalising | detecting | analysing | rendering | exporting
    progress REAL NOT NULL DEFAULT 0,
    stage_progress REAL NOT NULL DEFAULT 0,
    message TEXT,
    display_name TEXT NOT NULL,
    source_meta TEXT,              -- JSON (probe result + sha256)
    analysis_config TEXT,          -- JSON
    render_config TEXT,            -- JSON
    result TEXT,                   -- JSON summary pointer / headline numbers
    error TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    started_at REAL,
    finished_at REAL,
    worker_pid INTEGER,
    processing_fps REAL
);
CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created_at);
"""

ACTIVE = ("queued", "processing")
TERMINAL = ("completed", "failed", "cancelled", "interrupted")
JSON_FIELDS = ("source_meta", "analysis_config", "render_config", "result")


class JobStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=15000")
        try:
            yield conn
        finally:
            conn.close()

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in JSON_FIELDS:
            if d.get(k):
                d[k] = json.loads(d[k])
        return d

    def create(self, display_name: str, source_meta: dict) -> str:
        jid = uuid.uuid4().hex[:16]
        now = time.time()
        with self._conn() as c:
            c.execute(
                "INSERT INTO jobs(id, created_at, updated_at, status, display_name, source_meta) VALUES (?,?,?,?,?,?)",
                (jid, now, now, "uploaded", display_name, json.dumps(source_meta)),
            )
        return jid

    def get(self, jid: str) -> dict | None:
        with self._conn() as c:
            return self._decode(c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone())

    def list(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [self._decode(r) for r in rows]  # type: ignore[misc]

    def update(self, jid: str, **fields: Any) -> None:
        if not fields:
            return
        for k in JSON_FIELDS:
            if k in fields and fields[k] is not None and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k])
        fields["updated_at"] = time.time()
        cols = ", ".join(f"{k}=?" for k in fields)
        with self._conn() as c:
            c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), jid))

    def enqueue(self, jid: str, task: str, analysis: dict | None, render: dict | None) -> bool:
        """Queue a task unless the job is already queued/processing. Returns False if refused."""
        now = time.time()
        with self._conn() as c:
            cur = c.execute(
                "UPDATE jobs SET status='queued', task=?, stage=NULL, progress=0, stage_progress=0, message='Waiting for worker',"
                " error=NULL, cancel_requested=0, analysis_config=COALESCE(?, analysis_config),"
                " render_config=COALESCE(?, render_config), updated_at=?, started_at=NULL, finished_at=NULL"
                " WHERE id=? AND status NOT IN ('queued','processing')",
                (task, json.dumps(analysis) if analysis else None, json.dumps(render) if render else None, now, jid),
            )
            return cur.rowcount == 1

    def claim_next(self, pid: int) -> dict | None:
        """Atomically move the oldest queued job to processing."""
        now = time.time()
        with self._conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY updated_at LIMIT 1").fetchone()
            if row is None:
                c.execute("COMMIT")
                return None
            c.execute("UPDATE jobs SET status='processing', worker_pid=?, started_at=?, updated_at=? WHERE id=?",
                      (pid, now, now, row["id"]))
            c.execute("COMMIT")
        return self.get(row["id"])

    def request_cancel(self, jid: str) -> str | None:
        """Queued jobs are cancelled immediately; processing jobs get a flag the worker polls."""
        now = time.time()
        with self._conn() as c:
            c.execute("UPDATE jobs SET status='cancelled', message='Cancelled before start', finished_at=?, updated_at=?"
                      " WHERE id=? AND status='queued'", (now, now, jid))
            c.execute("UPDATE jobs SET cancel_requested=1, message='Cancelling...', updated_at=? WHERE id=? AND status='processing'",
                      (now, jid))
            row = c.execute("SELECT status FROM jobs WHERE id=?", (jid,)).fetchone()
        return row["status"] if row else None

    def cancel_requested(self, jid: str) -> bool:
        with self._conn() as c:
            row = c.execute("SELECT cancel_requested FROM jobs WHERE id=?", (jid,)).fetchone()
        return bool(row and row["cancel_requested"])

    def mark_interrupted(self, reason: str) -> int:
        """Called at start-up: no worker can be running yet, so any 'processing' job was interrupted."""
        now = time.time()
        with self._conn() as c:
            cur = c.execute(
                "UPDATE jobs SET status='interrupted', message=?, error=?, finished_at=?, updated_at=? WHERE status='processing'",
                (reason, reason, now, now),
            )
            return cur.rowcount

    def delete(self, jid: str) -> None:
        with self._conn() as c:
            c.execute("DELETE FROM jobs WHERE id=?", (jid,))
