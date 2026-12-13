"""这里记三件事：任务做到哪了，人同意了什么，文件到底写成没有。分别看 get_run、get_decision、get_effect。"""
from __future__ import annotations

import hashlib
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

EFFECT_NOT_SENT = "not-sent"
EFFECT_MAY_HAVE_SENT = "may-have-sent"
EFFECT_RESPONDED = "responded"
EFFECT_INTENT = "intent"      # may-have-sent: dispatch recorded, result unknown yet
EFFECT_SETTLED = "settled"    # responded: a concrete result is known
EFFECT_UNKNOWN = "unknown"    # intent recorded, but the handler crashed before settling

GRANT_ONCE = "allowed-once"
GRANT_SESSION = "allowed-session"
GRANT_PERMANENT = "allowed-permanent"
GRANT_REJECTED = "rejected"

INTEGRITY_ALGORITHM = "agnes-demo-sha256-v1"
_GENESIS_HASH = "0" * 64


# 如果历史记录前后对不上，查询时会标出异常。
class LedgerIntegrityError(RuntimeError):
    """Raised when the event hash chain is broken (E_LEDGER_INTEGRITY analogue)."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# 同一份资料每次都按相同顺序写成文字，核对时才能得到相同结果。
def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)


# 当前记录的校验值也取决于前一条。中间某条被改动，后面就可能接不上。
def _chain_hash(prev_hash: str, canonical: str) -> str:
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode("utf-8")).hexdigest()


# 每次请求都能从数据库找回任务，调用方只要记住 run_id。
class RunStore:
    """SQLite-backed teaching ledger.

    The ``events`` table is the only authority for run state. ``decisions`` and
    ``effects`` are denormalized registers (projections) kept for fast lookup;
    every mutation is also appended to the ledger.
    """

    def __init__(self, db_path: Path | str = DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    # 一次操作里的几次数据库修改要一起成功，出错时一起撤销。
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

    # 第一次打开数据库时准备好保存进度、审批和执行结果的表。
    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    prev_hash TEXT NOT NULL,
                    hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_run_seq ON events(run_id, seq);
                CREATE TABLE IF NOT EXISTS decisions (
                    invocation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    grant TEXT NOT NULL,
                    revision INTEGER NOT NULL,
                    consumed_effect_id TEXT,
                    policy_digest TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS effects (
                    invocation_id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    result_json TEXT,
                    created_at TEXT NOT NULL
                );
                """
            )


    # 每添一条记录都带上前一条的校验值，便于以后按顺序核对。
    def _append_event(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        now = _now()
        payload_json = _json(payload)
        row = connection.execute(
            "SELECT hash FROM events WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        prev_hash = row["hash"] if row else _GENESIS_HASH
        canonical = f"{event_type}\n{payload_json}"
        digest = _chain_hash(prev_hash, canonical)
        connection.execute(
            "INSERT INTO events(run_id, event_type, payload_json, prev_hash, hash, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, event_type, payload_json, prev_hash, digest, now),
        )
        connection.execute(
            "UPDATE runs SET updated_at = ? WHERE run_id = ?", (now, run_id)
        )
        return {
            "seq": None,
            "run_id": run_id,
            "type": event_type,
            "payload": payload,
            "prev_hash": prev_hash,
            "hash": digest,
            "created_at": now,
        }


    # 第一次存档时还没开始查销售数据，先记下用户问题和起始步骤。
    def create_run(self, run_id: str, state: dict[str, Any]) -> None:
        now = _now()
        with self._connection() as connection:
            connection.execute(
                "INSERT INTO runs(run_id, created_at, updated_at) VALUES (?, ?, ?)",
                (run_id, now, now),
            )
            self._append_event(connection, run_id, "run_created", {
                "status": state["status"],
                "state": state,
                "loop": state["loop"],
            })

    # 把进度和当时已有的资料一起保存。这样重启后才能继续用原来的草稿。
    def save_checkpoint(
        self,
        run_id: str,
        state: dict[str, Any],
        status: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Append a checkpoint event. The full snapshot travels in the payload,
        so run state remains a pure projection of the ledger."""
        with self._connection() as connection:
            if connection.execute(
                "SELECT 1 FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone() is None:
                raise KeyError(f"Run 不存在：{run_id}")
            body = dict(payload or {})
            body["status"] = status
            body["state"] = state
            self._append_event(connection, run_id, event_type, body)

    # 只想记录一件事时，不需要改任务进度。
    def record_event(
        self, run_id: str, event_type: str, payload: dict[str, Any] | None = None
    ) -> None:
        with self._connection() as connection:
            self._append_event(connection, run_id, event_type, payload or {})


    # 按发生顺序读取，后面的状态可能会取代前面的状态。
    def _read_events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT seq, event_type, payload_json, prev_hash, hash, created_at"
                " FROM events WHERE run_id = ? ORDER BY seq",
                (run_id,),
            ).fetchall()
        return [
            {
                "seq": row["seq"],
                "type": row["event_type"],
                "payload": json.loads(row["payload_json"]),
                "prev_hash": row["prev_hash"],
                "hash": row["hash"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_events(self, run_id: str) -> list[dict[str, Any]]:
        return self._read_events(run_id)

    # 例如先记下“写完草稿”，后来又记下“等待审批”，最后一次带状态的记录才是当前进度。
    def get_run(self, run_id: str) -> dict[str, Any] | None:
        events = self._read_events(run_id)
        if not events:
            return None
        status: str | None = None
        state: dict[str, Any] | None = None
        for event in events:
            if "state" in event["payload"]:
                status = event["payload"].get("status")
                state = event["payload"]["state"]
        return {
            "run_id": run_id,
            "status": status,
            "state": state,
            "created_at": events[0]["created_at"],
            "updated_at": events[-1]["created_at"],
        }

    # 从第一条开始重新计算，看看哪一条和保存时的内容对不上。
    def verify_integrity(self, run_id: str) -> bool:
        """Re-walk the chain and fail loudly if any link is broken."""
        events = self._read_events(run_id)
        expected = _GENESIS_HASH
        for event in events:
            canonical = f"{event['type']}\n{_json(event['payload'])}"
            if event["prev_hash"] != expected:
                raise LedgerIntegrityError(
                    f"Run {run_id} 事件 #{event['seq']} 的前驱哈希不连续"
                )
            digest = _chain_hash(expected, canonical)
            if event["hash"] != digest:
                raise LedgerIntegrityError(
                    f"Run {run_id} 事件 #{event['seq']} 的哈希不匹配，账本可能被篡改"
                )
            expected = digest
        return True


    # 审批按工具调用编号保存。同一个请求被重新决定时，版本号也会变化。
    def set_decision(
        self,
        run_id: str,
        invocation_id: str,
        grant: str,
        policy_digest: str | None = None,
    ) -> dict[str, Any]:
        if grant not in {
            GRANT_ONCE, GRANT_SESSION, GRANT_PERMANENT, GRANT_REJECTED
        }:
            raise ValueError(f"非法授权粒度：{grant}")
        now = _now()
        with self._connection() as connection:
            if connection.execute(
                "SELECT 1 FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone() is None:
                raise KeyError(f"Run 不存在：{run_id}")
            existing = connection.execute(
                "SELECT revision FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            revision = (existing["revision"] + 1) if existing else 1
            connection.execute(
                "INSERT INTO decisions(invocation_id, run_id, grant, revision,"
                " consumed_effect_id, policy_digest, created_at)"
                " VALUES (?, ?, ?, ?, NULL, ?, ?)"
                " ON CONFLICT(invocation_id) DO UPDATE SET"
                " grant = excluded.grant, revision = excluded.revision,"
                " policy_digest = excluded.policy_digest, created_at = excluded.created_at",
                (invocation_id, run_id, grant, revision, policy_digest, now),
            )
            self._append_event(connection, run_id, "approval_decided", {
                "invocation_id": invocation_id,
                "grant": grant,
                "revision": revision,
                "policy_digest": policy_digest,
            })
        return self.get_decision(invocation_id)

    # 找不到决定表示还没答复，和明确拒绝不同。
    def get_decision(self, invocation_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT invocation_id, run_id, grant, revision, consumed_effect_id,"
                " policy_digest, created_at FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        if row is None:
            return None
        return dict(row)

    # 一次性许可用过就留下标记，避免再次使用。
    def consume_decision(self, invocation_id: str, effect_id: str) -> bool:
        """Consume an allowed-once grant; returns False if already consumed.

        Session/permanent grants are not consumed. This is a teaching analogue
        of AGH's one-shot consumption + revision bump.
        """
        with self._connection() as connection:
            row = connection.execute(
                "SELECT grant, consumed_effect_id FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if row is None:
                return False
            if row["grant"] in {GRANT_SESSION, GRANT_PERMANENT}:
                return True
            if row["consumed_effect_id"] is not None:
                return False
            connection.execute(
                "UPDATE decisions SET consumed_effect_id = ?, revision = revision + 1"
                " WHERE invocation_id = ?",
                (effect_id, invocation_id),
            )
            return True


    # 实际执行前先写下“准备做这件事”。如果中途断了，至少知道要核对哪一笔。
    def record_effect_intent(self, run_id: str, invocation_id: str, tool_name: str) -> None:
        """Record that a dispatch is about to reach the outside world (may-have-sent)."""
        with self._connection() as connection:
            connection.execute(
                "INSERT OR IGNORE INTO effects(invocation_id, run_id, tool_name,"
                " status, result_json, created_at) VALUES (?, ?, ?, ?, NULL, ?)",
                (invocation_id, run_id, tool_name, EFFECT_INTENT, _now()),
            )
            self._append_event(connection, run_id, "effect_intent", {
                "invocation_id": invocation_id,
                "tool": tool_name,
            })

    # 拿到成功回执后把结果存起来，下次遇到同一个编号就能直接交回结果。
    def settle_effect(self, invocation_id: str, result: dict[str, Any]) -> dict[str, Any]:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT run_id, tool_name FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"effect 不存在：{invocation_id}")
            connection.execute(
                "UPDATE effects SET status = ?, result_json = ? WHERE invocation_id = ?",
                (EFFECT_SETTLED, _json(result), invocation_id),
            )
            self._append_event(connection, row["run_id"], "effect_settled", {
                "invocation_id": invocation_id,
                "tool": row["tool_name"],
            })
        return {"status": EFFECT_SETTLED, "result": result}

    # 没拿到回执不代表文件没写成。先记为未知，等待核实。
    def mark_effect_unknown(self, invocation_id: str) -> dict[str, Any]:
        """Mark an intent-only effect as uncertain: it must be reconciled by a human."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT run_id, tool_name FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"effect 不存在：{invocation_id}")
            connection.execute(
                "UPDATE effects SET status = ? WHERE invocation_id = ?",
                (EFFECT_UNKNOWN, invocation_id),
            )
            self._append_event(connection, row["run_id"], "effect_unknown", {
                "invocation_id": invocation_id,
                "tool": row["tool_name"],
            })
        return {"status": EFFECT_UNKNOWN, "invocation_id": invocation_id}

    # 人工核对后补上事实，不在这里重新调用工具。
    def reconcile_effect(self, invocation_id: str, happened: bool) -> dict[str, Any]:
        """Resolve an uncertain effect with a human answer; never auto-replay."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT run_id, tool_name, status FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            if row is None:
                raise KeyError(f"effect 不存在：{invocation_id}")
            if row["status"] != EFFECT_UNKNOWN:
                raise ValueError("只有状态为 unknown 的 effect 需要人工核对")
            result = {"happened": happened, "reconciled": True}
            connection.execute(
                "UPDATE effects SET status = ?, result_json = ? WHERE invocation_id = ?",
                (EFFECT_SETTLED, _json(result), invocation_id),
            )
            self._append_event(connection, row["run_id"], "effect_reconciled", {
                "invocation_id": invocation_id,
                "happened": happened,
            })
        return {"status": EFFECT_SETTLED, "result": result}

    # 用调用编号检查以前做没做过，避免恢复时重复写文件。
    def get_effect(self, invocation_id: str) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT invocation_id, run_id, tool_name, status, result_json, created_at"
                " FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["result"] = json.loads(row["result_json"]) if row["result_json"] else None
        return result

    # 只要还有结果不清楚的操作，就不能放心继续。
    def get_unknown_effects(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                "SELECT invocation_id, tool_name FROM effects"
                " WHERE run_id = ? AND status = ?",
                (run_id, EFFECT_UNKNOWN),
            ).fetchall()
        return [{"invocation_id": r["invocation_id"], "tool": r["tool_name"]} for r in rows]
