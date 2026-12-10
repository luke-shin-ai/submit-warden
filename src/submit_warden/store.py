"""Persistent state between runs: state.sqlite.

The agent's memory is not the chat history. It is this file: the last
snapshot hash per contest, the fields it compared, the actions it proposed
and the answer the user gave. A later run reads it and can withdraw an
approval that the new evidence no longer supports.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import ActionRequest, Notice, PriorState

SCHEMA = """
CREATE TABLE IF NOT EXISTS contests (
    contest_id TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    contest_id   TEXT NOT NULL,
    sha256       TEXT NOT NULL,
    path         TEXT NOT NULL,
    retrieved_at TEXT NOT NULL,
    payload      TEXT NOT NULL,
    UNIQUE (contest_id, sha256)
);
CREATE TABLE IF NOT EXISTS actions (
    action_id  TEXT PRIMARY KEY,
    contest_id TEXT NOT NULL,
    kind       TEXT NOT NULL,
    status     TEXT NOT NULL,
    fields     TEXT NOT NULL,
    summary    TEXT NOT NULL,
    evidence   TEXT NOT NULL,
    reason     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    supersedes TEXT,
    evidence_sha256 TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    contest_id TEXT NOT NULL,
    event      TEXT NOT NULL,
    payload    TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS preferences (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # LangGraph runs a tool in a worker thread, so the connection is
        # opened for cross thread use. Calls stay serial: one tool at a time,
        # one commit per statement.
        # The LangGraph checkpointer writes the same file from its own
        # connection. A short busy timeout made a long model run fail with
        # "database is locked" when both connections met; wait it out.
        self.conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=30)
        # WAL keeps a reader from blocking the writer. The checkpointer writes
        # the same file from its own connection while a tool runs, which is
        # exactly the pattern that used to raise "database is locked".
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA busy_timeout=60000")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        columns = {row[1] for row in self.conn.execute("PRAGMA table_info(actions)").fetchall()}
        if "evidence_sha256" not in columns:
            self.conn.execute("ALTER TABLE actions ADD COLUMN evidence_sha256 TEXT NOT NULL DEFAULT ''")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # contests ---------------------------------------------------------
    def upsert_contest(self, state: PriorState, updated_at: str) -> None:
        self.conn.execute(
            "INSERT INTO contests (contest_id, payload, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(contest_id) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
            (state.contest_id, json.dumps(state.to_dict(), ensure_ascii=False), updated_at),
        )
        self.conn.commit()

    def get_contest(self, contest_id: str) -> PriorState | None:
        row = self.conn.execute("SELECT payload FROM contests WHERE contest_id = ?", (contest_id,)).fetchone()
        if not row:
            return None
        return PriorState.from_dict(json.loads(row["payload"]))

    # snapshots --------------------------------------------------------
    def record_snapshot(self, notice: Notice, sha256: str, path: str) -> None:
        self.conn.execute(
            "INSERT OR IGNORE INTO snapshots (contest_id, sha256, path, retrieved_at, payload) "
            "VALUES (?, ?, ?, ?, ?)",
            (notice.contest_id, sha256, path, notice.retrieved_at,
             json.dumps(notice.to_dict(), ensure_ascii=False)),
        )
        self.conn.commit()

    def latest_snapshot(self, contest_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT sha256, path, retrieved_at, payload FROM snapshots "
            "WHERE contest_id = ? ORDER BY id DESC LIMIT 1",
            (contest_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "sha256": row["sha256"],
            "path": row["path"],
            "retrieved_at": row["retrieved_at"],
            "notice": json.loads(row["payload"]),
        }

    # actions ----------------------------------------------------------
    def save_action(self, action: ActionRequest, updated_at: str) -> None:
        self.conn.execute(
            "INSERT INTO actions (action_id, contest_id, kind, status, fields, summary, evidence, reason, "
            "created_at, updated_at, supersedes, evidence_sha256) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(action_id) DO UPDATE SET status = excluded.status, summary = excluded.summary, "
            "evidence = excluded.evidence, reason = excluded.reason, updated_at = excluded.updated_at, "
            "evidence_sha256 = excluded.evidence_sha256",
            (
                action.action_id,
                action.contest_id,
                action.kind,
                action.status,
                json.dumps(action.fields, ensure_ascii=False),
                action.summary,
                json.dumps(action.evidence, ensure_ascii=False),
                action.reason,
                action.created_at,
                updated_at,
                action.supersedes,
                action.evidence_sha256,
            ),
        )
        self.conn.commit()

    def update_action_status(self, action_id: str, status: str, reason: str, updated_at: str) -> None:
        self.conn.execute(
            "UPDATE actions SET status = ?, reason = ?, updated_at = ? WHERE action_id = ?",
            (status, reason, updated_at, action_id),
        )
        self.conn.commit()

    def open_actions(self, contest_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM actions WHERE contest_id = ? AND status IN ('PROPOSED', 'APPROVED') "
            "ORDER BY created_at",
            (contest_id,),
        ).fetchall()
        return [
            {
                "action_id": row["action_id"],
                "contest_id": row["contest_id"],
                "kind": row["kind"],
                "status": row["status"],
                "fields": json.loads(row["fields"]),
                "summary": row["summary"],
                "evidence": json.loads(row["evidence"]),
                "reason": row["reason"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "supersedes": row["supersedes"],
                "evidence_sha256": row["evidence_sha256"],
            }
            for row in rows
        ]

    def get_action(self, action_id: str) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT * FROM actions WHERE action_id = ?", (action_id,)).fetchone()
        if not row:
            return None
        return {
            "action_id": row["action_id"],
            "contest_id": row["contest_id"],
            "kind": row["kind"],
            "status": row["status"],
            "fields": json.loads(row["fields"]),
            "summary": row["summary"],
            "evidence": json.loads(row["evidence"]),
            "reason": row["reason"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "supersedes": row["supersedes"],
            "evidence_sha256": row["evidence_sha256"],
        }

    # events -----------------------------------------------------------
    def log_event(self, ts: str, contest_id: str, event: str, payload: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO events (ts, contest_id, event, payload) VALUES (?, ?, ?, ?)",
            (ts, contest_id, event, json.dumps(payload, ensure_ascii=False)),
        )
        self.conn.commit()

    def events(self, contest_id: str | None = None) -> list[dict[str, Any]]:
        if contest_id:
            rows = self.conn.execute(
                "SELECT * FROM events WHERE contest_id = ? ORDER BY id", (contest_id,)
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM events ORDER BY id").fetchall()
        return [
            {"id": row["id"], "ts": row["ts"], "contest_id": row["contest_id"],
             "event": row["event"], "payload": json.loads(row["payload"])}
            for row in rows
        ]

    # preferences ------------------------------------------------------
    def set_preference(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO preferences (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        self.conn.commit()

    def get_preference(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM preferences WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def all_preferences(self) -> dict[str, str]:
        rows = self.conn.execute("SELECT key, value FROM preferences").fetchall()
        return {row["key"]: row["value"] for row in rows}
