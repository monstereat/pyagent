# 先看 get_run 如何从历史找回最近的检查点，再看工具执行前后的 intent 与 settled 如何帮我们判断是否需要重做。
"""Integrity-checked event ledger and derived projections for the Agnes demo.

Teaching points encoded here:

1. The event ledger is the single source of truth for run STATE. Run state and
   status are *replayed* from checkpoint events, never stored as a mutable
   column next to the log. This avoids the "two authorities" anti-pattern.
2. Every event is hash-chained (JCS-ish canonical serialization), so tampering
   or gaps are detectable on open.
3. Decisions are immutable registers with a revision counter and a one-shot
   consumption binding, not a single mutable boolean verdict.
4. Effects carry a dispatch status (intent / settled / unknown) so the runtime
   can distinguish "never sent", "may have been sent", and "responded".
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用摘要指纹比较两份内容是否发生变化。
import hashlib
# 用 JSON 在 Python 对象和可存储的文本之间转换。
import json
# 用本地数据库记录进度，服务重启后仍能按编号找回。
import sqlite3
# 让 with 代码块退出时自动处理数据库连接，即使中途报错也会清理。
from contextlib import contextmanager
# 给记录加上带时区的时间，便于按时间追踪一次运行。
from datetime import datetime, timezone
# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path
# 标明事件可以携带不同字段，数据库连接会交给 with 块临时使用。
from typing import Any, Iterator

# 以模块位置找到项目目录，避免依赖启动命令所在位置。
PROJECT_ROOT = Path(__file__).resolve().parents[3]
# 本地实验产生的进度和报告都放在这里。
DATA_ROOT = PROJECT_ROOT / ".tmp" / "agnes-demo"
# 重启后仍从同一个 SQLite 文件读取任务。
DB_PATH = DATA_ROOT / "runtime.sqlite3"
# 正式生成的 Markdown 报告单独存放，便于人工核对。
REPORT_ROOT = DATA_ROOT / "reports"

# 这个标签表示尚未发出操作。实际查库时，没有对应记录就按尚未发出处理。
EFFECT_NOT_SENT = "not-sent"
# 发出后尚无确认，不能据此判断成功或失败。
EFFECT_MAY_HAVE_SENT = "may-have-sent"
# 已经拿到明确答复时可以结束等待。
EFFECT_RESPONDED = "responded"
# 实际落库先写 intent，说明即将调用工具，尚无结果。
EFFECT_INTENT = "intent"      # may-have-sent: dispatch recorded, result unknown yet
# settled 说明已经有确定结论，核对后确认未发生也算有结论。
EFFECT_SETTLED = "settled"    # responded: a concrete result is known
# unknown 说明执行或确认结果时出错，需要查证实际发生了什么。
EFFECT_UNKNOWN = "unknown"    # intent recorded, but the handler crashed before settling

# 一次性授权会记下被哪次操作用过。
GRANT_ONCE = "allowed-once"
# 会话级许可仍通过调用编号查找。
GRANT_SESSION = "allowed-session"
# 长期许可也要核对工具配置，不能自动套给另一个编号。
GRANT_PERMANENT = "allowed-permanent"
# 明确拒绝和仍未作决定要分开记录。
GRANT_REJECTED = "rejected"

# 标明这套事件指纹使用的算法版本。
INTEGRITY_ALGORITHM = "agnes-demo-sha256-v1"
# 首条事件前没有历史，约定用 64 个零作起点。
_GENESIS_HASH = "0" * 64


# 单独区分事件链断裂，查询时可以提示完整性检查失败。
class LedgerIntegrityError(RuntimeError):
    """Raised when the event hash chain is broken (E_LEDGER_INTEGRITY analogue)."""


# 给新事件和进度变化生成统一时间。
def _now() -> str:
    # 用带时区的文字保存时间，便于排序和跨环境查看。
    return datetime.now(timezone.utc).isoformat()


# 同一份数据要能生成完全一样的文字，否则重新计算指纹会不同。
def _json(value: Any) -> str:
    # 固定键的顺序并去掉多余空白，让字典插入顺序不影响结果。
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)


# 把上一条指纹和本次资料一起计算，串起同一任务的事件。
def _chain_hash(prev_hash: str, canonical: str) -> str:
    # 先按统一编码转为字节，再计算可存入数据库的十六进制摘要。
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode("utf-8")).hexdigest()


# 集中保存任务进度、人工决定和工具执行结果。
class RunStore:
    """SQLite-backed teaching ledger.

    The ``events`` table is the only authority for run state. ``decisions`` and
    ``effects`` are denormalized registers (projections) kept for fast lookup;
    every mutation is also appended to the ledger.
    """

    # 默认使用项目数据库，测试时可以传入独立文件。
    def __init__(self, db_path: Path | str = DB_PATH):
        # 统一成路径对象便于处理父目录。
        self.db_path = Path(db_path)
        # 数据库所在目录必须先存在。
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # 首次使用时准备各张表，已有数据保留。
        self._initialize()

    # 把连接的获取和释放包成可用于 with 的方法。
    @contextmanager
    # 调用者只管写本次操作，提交、回滚和关闭在这里统一处理。
    def _connection(self) -> Iterator[sqlite3.Connection]:
        # 数据库被占用时最多等待约 10 秒。
        connection = sqlite3.connect(self.db_path, timeout=10)
        # 允许通过列名读取结果，避免按位置猜每一列的意义。
        connection.row_factory = sqlite3.Row
        # 让使用连接的代码也受下面的出错处理保护。
        try:
            # 暂时把连接交给 with 内的代码，执行结束后回到这里。
            yield connection
            # 正常结束时将本批数据库修改一起确认。
            connection.commit()
        # 中途失败就不应留下只完成一半的数据库修改。
        except Exception:
            # 撤销当前尚未提交的数据库操作，磁盘上的报告不会跟着撤销。
            connection.rollback()
            # 把原始错误交还上层处理。
            raise
        # 无论成功还是失败都要释放连接。
        finally:
            # 关闭本次连接，避免一直占用数据库文件。
            connection.close()

    # 为第一次运行建立存储结构。
    def _initialize(self) -> None:
        # 所有建表语句使用同一个连接。
        with self._connection() as connection:
            # 让修改先写入单独的日志文件，方便读写并存。
            connection.execute("PRAGMA journal_mode=WAL")
            # runs 记任务编号和时间，events 按序保存过程和进度。
            # decisions 按调用编号记哪些操作获准执行，effects 记这次操作到底有没有已知结果。
            # 索引按任务编号和顺序号组织，方便只回看某个任务的历史。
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


    # 所有新事件都走这里，保证每条都能接上前一条的指纹。
    def _append_event(
        self,
        connection: sqlite3.Connection,
        run_id: str,
        event_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any]:
        # 用同一时间标注新事件和任务的最近变化。
        now = _now()
        # 先固定要保存的文字，稍后也用它计算指纹。
        payload_json = _json(payload)
        # 只查同一任务最后一条事件，其他任务的写入不会混入本链。
        row = connection.execute(
            "SELECT hash FROM events WHERE run_id = ? ORDER BY seq DESC LIMIT 1",
            (run_id,),
        ).fetchone()
        # 首次记录从全零指纹开始，后续沿用上一条的结果。
        prev_hash = row["hash"] if row else _GENESIS_HASH
        # 把事件类型与内容一起纳入检查，避免只比对正文。
        canonical = f"{event_type}\n{payload_json}"
        # 用上一条指纹和本次资料算出当前指纹。
        digest = _chain_hash(prev_hash, canonical)
        # 将两份指纹和这次发生的事实一起写入历史。
        connection.execute(
            "INSERT INTO events(run_id, event_type, payload_json, prev_hash, hash, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, event_type, payload_json, prev_hash, digest, now),
        )
        # 同步更新任务最后活动时间。
        connection.execute(
            "UPDATE runs SET updated_at = ? WHERE run_id = ?", (now, run_id)
        )
        # 返回本次事件的内容，实际顺序号由数据库分配。
        return {
            "seq": None,
            "run_id": run_id,
            "type": event_type,
            "payload": payload,
            "prev_hash": prev_hash,
            "hash": digest,
            "created_at": now,
        }


    # 创建新任务时就记录起始进度，以便后续恢复。
    def create_run(self, run_id: str, state: dict[str, Any]) -> None:
        # 初次创建和初次更新发生在同一时刻。
        now = _now()
        # 让任务登记和第一条记录一起成功或失败。
        with self._connection() as connection:
            # 先为这个编号建立任务记录。
            connection.execute(
                "INSERT INTO runs(run_id, created_at, updated_at) VALUES (?, ?, ?)",
                (run_id, now, now),
            )
            # 把初始步骤、工作流版本和任务数据一起存为第一次快照。
            self._append_event(connection, run_id, "run_created", {
                "status": state["status"],
                "state": state,
                "loop": state["loop"],
            })

    # 在关键步骤保存恢复所需的完整状态。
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
        # 确认任务存在和保存进度共用这次连接。
        with self._connection() as connection:
            # 先按编号检查任务，防止产生无归属的快照。
            if connection.execute(
                "SELECT 1 FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone() is None:
                # 找不到任务时交给接口返回 404。
                raise KeyError(f"Run 不存在：{run_id}")
            # 复制本次额外说明，避免修改调用者传来的字典。
            body = dict(payload or {})
            # 记下正在运行、等待审批或已结束等当前阶段。
            body["status"] = status
            # 保存继续执行所需的步骤位置、已有数据和待办调用。
            body["state"] = state
            # 把快照作为一条新事件追加，旧检查点仍可回看。
            self._append_event(connection, run_id, event_type, body)

    # 普通事件只补充发生过什么，无需每次都保存全部进度。
    def record_event(
        self, run_id: str, event_type: str, payload: dict[str, Any] | None = None
    ) -> None:
        # 让这次事件追加独立提交。
        with self._connection() as connection:
            # 没有额外信息时仍保留事件类型与时间。
            self._append_event(connection, run_id, event_type, payload or {})


    # 读取一个任务的完整事件历史。
    def _read_events(self, run_id: str) -> list[dict[str, Any]]:
        # 只在查询期间持有连接。
        with self._connection() as connection:
            # 按数据库分配的顺序读取，避免同一秒内多条事件排错。
            rows = connection.execute(
                "SELECT seq, event_type, payload_json, prev_hash, hash, created_at"
                " FROM events WHERE run_id = ? ORDER BY seq",
                (run_id,),
            ).fetchall()
        # 把数据库里的 JSON 文字恢复成可以按字段访问的内容。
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

    # 给接口提供回看历史的入口。
    def get_events(self, run_id: str) -> list[dict[str, Any]]:
        # 和恢复进度使用同样的排序规则。
        return self._read_events(run_id)

    # 从历史还原最新任务进度，不需要重新执行里面的操作。
    def get_run(self, run_id: str) -> dict[str, Any] | None:
        # 只读取要查询的这一份任务。
        events = self._read_events(run_id)
        # 连初始化事件都没有时无法恢复进度。
        if not events:
            # 由上层判断是否返回未找到。
            return None
        # 还没看到第一份检查点时无法判断阶段。
        status: str | None = None
        # 同样先不假定任务已经完成了哪些步骤。
        state: dict[str, Any] | None = None
        # 从最早事件往后走，新的快照会替代旧值。
        for event in events:
            # 只有附带完整进度的事件才改变恢复位置。
            if "state" in event["payload"]:
                # 取出该快照对应的运行阶段。
                status = event["payload"].get("status")
                # 保留与这个阶段同时保存的数据。
                state = event["payload"]["state"]
        # 返回最后一份进度，时间范围取首尾两条事件。
        return {
            "run_id": run_id,
            "status": status,
            "state": state,
            "created_at": events[0]["created_at"],
            "updated_at": events[-1]["created_at"],
        }

    # 重新计算每条指纹，检查已保存的内容和顺序能否对上。
    def verify_integrity(self, run_id: str) -> bool:
        """Re-walk the chain and fail loudly if any link is broken."""
        # 校验需要同一个任务的全部记录。
        events = self._read_events(run_id)
        # 从创建时约定的起点开始比对。
        expected = _GENESIS_HASH
        # 后一条的检查依赖前一条已经算出的结果。
        for event in events:
            # 按写入时的规则还原参与计算的文字。
            canonical = f"{event['type']}\n{_json(event['payload'])}"
            # 当前记录声称的上一个指纹必须接得上。
            if event["prev_hash"] != expected:
                # 指出链条从哪条记录开始断开。
                raise LedgerIntegrityError(
                    f"Run {run_id} 事件 #{event['seq']} 的前驱哈希不连续"
                )
            # 自己重算一次，不能只相信数据库里的指纹。
            digest = _chain_hash(expected, canonical)
            # 比较当前事件的内容和保存时的指纹。
            if event["hash"] != digest:
                # 不一致时标明是哪条事件内容有异常。
                raise LedgerIntegrityError(
                    f"Run {run_id} 事件 #{event['seq']} 的哈希不匹配，账本可能被篡改"
                )
            # 本条通过后，用它作为下一条的检查依据。
            expected = digest
        # 现有各条记录能互相对上，不证明报告文件仍然存在。
        return True


    # 为指定工具调用记录一份新的审批决定。
    def set_decision(
        self,
        run_id: str,
        invocation_id: str,
        grant: str,
        policy_digest: str | None = None,
    ) -> dict[str, Any]:
        # 只接受约定的授权范围或明确拒绝。
        if grant not in {
            GRANT_ONCE, GRANT_SESSION, GRANT_PERMANENT, GRANT_REJECTED
        }:
            # 阻止拼错的许可值进入数据库。
            raise ValueError(f"非法授权粒度：{grant}")
        # 记下用户作决定的时间。
        now = _now()
        # 决定记录和审批事件放在同一批写入中。
        with self._connection() as connection:
            # 先检查这个任务确实存在。
            if connection.execute(
                "SELECT 1 FROM runs WHERE run_id = ?", (run_id,)
            ).fetchone() is None:
                # 避免为不存在的报告登记许可。
                raise KeyError(f"Run 不存在：{run_id}")
            # 读取这次调用此前决定的版本号。
            existing = connection.execute(
                "SELECT revision FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            # 首次从 1 开始，后续每次修改都能看出版本变化。
            revision = (existing["revision"] + 1) if existing else 1
            # 新决定首次插入，已有记录则更新授权和对应的工具指纹。
            connection.execute(
                "INSERT INTO decisions(invocation_id, run_id, grant, revision,"
                " consumed_effect_id, policy_digest, created_at)"
                " VALUES (?, ?, ?, ?, NULL, ?, ?)"
                " ON CONFLICT(invocation_id) DO UPDATE SET"
                " grant = excluded.grant, revision = excluded.revision,"
                " policy_digest = excluded.policy_digest, created_at = excluded.created_at",
                (invocation_id, run_id, grant, revision, policy_digest, now),
            )
            # 把决定和版本同时追加到历史，方便回看变更。
            self._append_event(connection, run_id, "approval_decided", {
                "invocation_id": invocation_id,
                "grant": grant,
                "revision": revision,
                "policy_digest": policy_digest,
            })
        # 重新读取刚才保存的结果，交还审批服务。
        return self.get_decision(invocation_id)

    # 工具执行前按调用编号检查有没有人作过决定。
    def get_decision(self, invocation_id: str) -> dict[str, Any] | None:
        # 只读取审批记录，不在查询时消耗授权。
        with self._connection() as connection:
            # 同时查出许可、版本、使用情况和对应配置指纹。
            row = connection.execute(
                "SELECT invocation_id, run_id, grant, revision, consumed_effect_id,"
                " policy_digest, created_at FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        # 没有行表示还未审批。
        if row is None:
            # 让上层暂停并等待用户选择。
            return None
        # 交回可按字段读取的决定。
        return dict(row)

    # 登记一次许可已经用在哪个操作上，避免重复使用。
    def consume_decision(self, invocation_id: str, effect_id: str) -> bool:
        """Consume an allowed-once grant; returns False if already consumed.

        Session/permanent grants are not consumed. This is a teaching analogue
        of AGH's one-shot consumption + revision bump.
        """
        # 在同一连接内检查并记录本次使用。
        with self._connection() as connection:
            # 只需要知道授权种类和以前是否已经消费。
            row = connection.execute(
                "SELECT grant, consumed_effect_id FROM decisions WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            # 没有决定就不能登记使用。
            if row is None:
                # 让执行器拒绝继续。
                return False
            # 较长期限的许可不按一次性方式扣除。
            if row["grant"] in {GRANT_SESSION, GRANT_PERMANENT}:
                # 本次不改变它的使用记录。
                return True
            # 一次性许可已经关联过实际操作时不能再用。
            if row["consumed_effect_id"] is not None:
                # 提醒执行器这份决定已被使用。
                return False
            # 填入本次操作编号，同时提高记录版本。
            connection.execute(
                "UPDATE decisions SET consumed_effect_id = ?, revision = revision + 1"
                " WHERE invocation_id = ?",
                (effect_id, invocation_id),
            )
            # 允许执行器继续后面的意图登记。
            return True


    # 真正调用工具之前先留下即将执行的证据。
    def record_effect_intent(self, run_id: str, invocation_id: str, tool_name: str) -> None:
        """Record that a dispatch is about to reach the outside world (may-have-sent)."""
        # 把查询用的记录和过程事件一起保存。
        with self._connection() as connection:
            # 新调用先记 intent，重复编号不会覆盖原来已经确定的结果。
            connection.execute(
                "INSERT OR IGNORE INTO effects(invocation_id, run_id, tool_name,"
                " status, result_json, created_at) VALUES (?, ?, ?, ?, NULL, ?)",
                (invocation_id, run_id, tool_name, EFFECT_INTENT, _now()),
            )
            # 让查询轨迹的人知道从哪一步开始操作可能已经发生。
            self._append_event(connection, run_id, "effect_intent", {
                "invocation_id": invocation_id,
                "tool": tool_name,
            })

    # 工具给出明确结果后补齐先前的意图记录。
    def settle_effect(self, invocation_id: str, result: dict[str, Any]) -> dict[str, Any]:
        # 更新结果和记成功事件要保持一致。
        with self._connection() as connection:
            # 查出这次调用属于哪个任务、使用了什么工具。
            row = connection.execute(
                "SELECT run_id, tool_name FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            # 必须先有意图记录才能确认结果。
            if row is None:
                # 缺失时指出具体调用编号。
                raise KeyError(f"effect 不存在：{invocation_id}")
            # 把返回数据序列化保存，同时标为已有明确结论。
            connection.execute(
                "UPDATE effects SET status = ?, result_json = ? WHERE invocation_id = ?",
                (EFFECT_SETTLED, _json(result), invocation_id),
            )
            # 在原任务的事件里标出这次工具已有结果。
            self._append_event(connection, row["run_id"], "effect_settled", {
                "invocation_id": invocation_id,
                "tool": row["tool_name"],
            })
        # 交回确认状态和可复用的结果。
        return {"status": EFFECT_SETTLED, "result": result}

    # 发生异常后保留不确定性，避免误把可能成功的写入当作失败重试。
    def mark_effect_unknown(self, invocation_id: str) -> dict[str, Any]:
        """Mark an intent-only effect as uncertain: it must be reconciled by a human."""
        # 同时更新查询记录与历史事件。
        with self._connection() as connection:
            # 找出需要挂起的任务及出错工具。
            row = connection.execute(
                "SELECT run_id, tool_name FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            # 没有对应的操作就不能凭空登记一次异常。
            if row is None:
                # 把调用编号交给上层排查。
                raise KeyError(f"effect 不存在：{invocation_id}")
            # 标为 unknown，提醒后续流程需要核实。
            connection.execute(
                "UPDATE effects SET status = ? WHERE invocation_id = ?",
                (EFFECT_UNKNOWN, invocation_id),
            )
            # 让前端能沿事件查到哪次调用的结果缺失。
            self._append_event(connection, row["run_id"], "effect_unknown", {
                "invocation_id": invocation_id,
                "tool": row["tool_name"],
            })
        # 返回待核对的精确编号。
        return {"status": EFFECT_UNKNOWN, "invocation_id": invocation_id}

    # 人工查清操作是否真实发生以后补记结果。
    def reconcile_effect(self, invocation_id: str, happened: bool) -> dict[str, Any]:
        """Resolve an uncertain effect with a human answer; never auto-replay."""
        # 把人工核实结论和事件一同保存。
        with self._connection() as connection:
            # 读取当前状态，防止对已经解决的问题重复核对。
            row = connection.execute(
                "SELECT run_id, tool_name, status FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
            # 找不到原操作就无法确认结果。
            if row is None:
                # 指出缺失的是哪次操作。
                raise KeyError(f"effect 不存在：{invocation_id}")
            # 只允许更新明确标成 unknown 的记录。
            if row["status"] != EFFECT_UNKNOWN:
                # 阻止核对接口把已有结果改成另一个结论。
                raise ValueError("只有状态为 unknown 的 effect 需要人工核对")
            # 标明结果由人工核实，保留发生和未发生两种可能。
            result = {"happened": happened, "reconciled": True}
            # 把人工结论保存为确定结果，不直接再次执行工具。
            connection.execute(
                "UPDATE effects SET status = ?, result_json = ? WHERE invocation_id = ?",
                (EFFECT_SETTLED, _json(result), invocation_id),
            )
            # 留下人工核实的历史依据。
            self._append_event(connection, row["run_id"], "effect_reconciled", {
                "invocation_id": invocation_id,
                "happened": happened,
            })
        # 已有明确事实，是否继续由外层工作流判断。
        return {"status": EFFECT_SETTLED, "result": result}

    # 按原调用编号查此前是否已经尝试过操作。
    def get_effect(self, invocation_id: str) -> dict[str, Any] | None:
        # 查询期间单独打开连接。
        with self._connection() as connection:
            # 同时取出所属任务、工具、执行状态和可复用结果。
            row = connection.execute(
                "SELECT invocation_id, run_id, tool_name, status, result_json, created_at"
                " FROM effects WHERE invocation_id = ?",
                (invocation_id,),
            ).fetchone()
        # 找不到记录说明账本里还没有这次操作。
        if row is None:
            # 让执行器继续首次调用的检查。
            return None
        # 将查询行转成可以补充字段的字典。
        result = dict(row)
        # 有保存结果才解析 JSON，未确认时仍保留空值。
        result["result"] = json.loads(row["result_json"]) if row["result_json"] else None
        # 交给执行器判断复用结果还是等待核实。
        return result

    # 恢复前检查同一任务还有哪些操作结果未知。
    def get_unknown_effects(self, run_id: str) -> list[dict[str, Any]]:
        # 只读查询不改变执行状态。
        with self._connection() as connection:
            # 限定在当前任务且只挑 unknown 记录。
            rows = connection.execute(
                "SELECT invocation_id, tool_name FROM effects"
                " WHERE run_id = ? AND status = ?",
                (run_id, EFFECT_UNKNOWN),
            ).fetchall()
        # 返回需要核查的编号和工具名，空清单表示没有此类待办。
        return [{"invocation_id": r["invocation_id"], "tool": r["tool_name"]} for r in rows]
