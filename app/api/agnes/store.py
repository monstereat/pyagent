"""Durable run checkpoints and an append-only event journal for the Agnes demo."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = PROJECT_ROOT / ".tmp" / "agnes-demo"
DB_PATH = DATA_ROOT / "runtime.sqlite3"
REPORT_ROOT = DATA_ROOT / "reports"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


class RunStore:
    """SQLite-backed teaching store: checkpoint + event append happen in one transaction."""

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self.db_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events(run_id, seq);
                CREATE TABLE IF NOT EXISTS decisions (
                    invocation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    verdict TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS effects (
                    invocation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    @staticmethod
    def _insert_event(
        connection: sqlite3.Connection,
        run_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        connection.execute(
            "INSERT INTO events(run_id, event_type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            (run_id, event_type, _json(payload or {}), _now()),
        )

    def create_run(self, run_id: str, state: dict[str, Any]) -> None:
        now = _now()
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO runs(run_id, status, state_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (run_id, state["status"], _json(state), now, now),
            )
            self._insert_event(connection, run_id, "run_created", {
                "loop": state["loop"],
                "status": state["status"],
            })

    def save_checkpoint(
        self,
        run_id: str,
        state: dict[str, Any],
        status: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        with self._connection() as connection:
            cursor = connection.execute(
                "UPDATE runs SET status = ?, state_json = ?, updated_at = ? WHERE run_id = ?",
                (status, _json(state), _now(), run_id),
            )
            if cursor.rowcount != 1:
                raise KeyError(f"Run 不存在：{run_id}")
            self._insert_event(connection, run_id, event_type, payload)

    def record_event(
        self,
        run_id: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        with self._connection() as connection:
            self._insert_event(connection, run_id, event_type, payload)

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT run_id, status, state_json, created_at, updated_at FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "status": row["status"],
            "state": json.loads(row["state_json"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def get_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT seq, event_type, payload_json, created_at FROM events WHERE run_id = ? ORDER BY seq",
                (run_id,),
            ).fetchall()
        return [
            {
                "seq": row["seq"],
                "type": row["event_type"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def set_decision(self, run_id: str, invocation_id: str, verdict: str) -> None:
        if verdict not in {"approved", "rejected"}:
            raise ValueError("审批结果只能是 approved 或 rejected")
        with self._connection() as connection:
            if connection.execute(
                "SELECT 1 FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone() is None:
                raise KeyError(f"Run 不存在：{run_id}")
            if connection.execute(
                "SELECT 1 FROM decisions WHERE invocation_id = ?", (invocation_id,)
            ).fetchone():
                raise ValueError("这个工具调用已经提交过审批结果")
            connection.execute(
                "INSERT INTO decisions(invocation_id, run_id, verdict, created_at) VALUES (?, ?, ?, ?)",
                (invocation_id, run_id, verdict, _now()),
            )
            self._insert_event(connection, run_id, "approval_decided", {
                "invocation_id": invocation_id,
                "verdict": verdict,
            })

    def get_decision(self, invocation_id: str) -> str | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT verdict FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        return row["verdict"] if row else None

    def get_effect(self, invocation_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT run_id, tool_name, result_json FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "run_id": row["run_id"],
            "tool_name": row["tool_name"],
            "result": json.loads(row["result_json"]),
        }

    def save_effect(
        self,
        run_id: str,
        invocation_id: str,
        tool_name: str,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        with self._connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO effects(invocation_id, run_id, tool_name, result_json, created_at) VALUES (?, ?, ?, ?, ?)",
                (invocation_id, run_id, tool_name, _json(result), _now()),
            )
            row = connection.execute(
                "SELECT run_id, tool_name, result_json FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        if row["run_id"] != run_id or row["tool_name"] != tool_name:
            raise ValueError("invocation_id 已绑定到其他工具调用")
        return {
            "run_id": row["run_id"],
            "tool_name": row["tool_name"],
            "result": json.loads(row["result_json"]),
        }
