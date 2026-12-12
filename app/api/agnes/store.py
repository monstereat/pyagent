# 用 SQLite 记录运行状态、事件、审批结论与已执行的工具副作用。
"""Durable run checkpoints and an append-only event journal for the Agnes demo."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 导入 `json`，供本模块调用。
import json
# 导入 `sqlite3`，供本模块调用。
import sqlite3
# 从 `contextlib` 导入 `contextmanager`。
from contextlib import contextmanager
# 从 `datetime` 导入 `datetime`、`timezone`。
from datetime import datetime, timezone
# 从 `pathlib` 导入 `Path`。
from pathlib import Path
# 从 `typing` 导入 `Any`、`Iterator`。
from typing import Any, Iterator

# 将`Path(__file__).resolve().parents[3]`保存到 `PROJECT_ROOT`。
PROJECT_ROOT = Path(__file__).resolve().parents[3]
# 将`PROJECT_ROOT / '.tmp' / 'agnes-demo'`保存到 `DATA_ROOT`。
DATA_ROOT = PROJECT_ROOT / ".tmp" / "agnes-demo"
# 将`DATA_ROOT / 'runtime.sqlite3'`保存到 `DB_PATH`。
DB_PATH = DATA_ROOT / "runtime.sqlite3"
# 将`DATA_ROOT / 'reports'`保存到 `REPORT_ROOT`。
REPORT_ROOT = DATA_ROOT / "reports"


# 定义函数 `_now`。
def _now() -> str:
    # 向调用方返回转为 ISO 格式的时间字符串。
    return datetime.now(timezone.utc).isoformat()


# 定义函数 `_json`。
def _json(value: Any) -> str:
    # 向调用方返回把 Python 数据编码为 JSON 文本。
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


# 声明 `RunStore`，把相关状态和操作放在一起。
class RunStore:
    # 文档字符串，说明当前类或函数的职责。
    """SQLite-backed teaching store: checkpoint + event append happen in one transaction."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, db_path: Path | str = DB_PATH):
        # 将调用 `Path`保存到 `self.db_path`。
        self.db_path = Path(db_path)
        # 按需创建目录。
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        # 调用 `_initialize`。
        self._initialize()

    # 把生成器包装成上下文管理器，成对管理资源。
    @contextmanager
    # 定义函数 `_connection`。
    def _connection(self) -> Iterator[sqlite3.Connection]:
        # 将调用 `connect`保存到 `connection`。
        connection = sqlite3.connect(self.db_path, timeout=10)
        # 将`sqlite3`的`Row`保存到 `connection.row_factory`。
        connection.row_factory = sqlite3.Row
        # 尝试执行下方逻辑，发生异常时转交对应处理分支。
        try:
            # `(yield connection)`。
            yield connection
            # 调用 `commit`。
            connection.commit()
        # 捕获 `Exception`，按此分支处理。
        except Exception:
            # 调用 `rollback`。
            connection.rollback()
            # 把当前异常继续向上传递。
            raise
        # 无论前面成功或失败都执行下方清理。
        finally:
            # 调用 `close`。
            connection.close()

    # 定义函数 `_initialize`。
    def _initialize(self) -> None:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 执行指定的数据库语句或工具逻辑。
            connection.execute("PRAGMA journal_mode=WAL")
            # 初始化运行、事件、审批和工具结果四张表，并为事件回放建立索引。
            connection.executescript(
                # 本行定义的文本。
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
            # 结束当前参数列表或数据容器，回到外层表达式。
            )

    # 允许从类或实例调用，函数无需接收实例。
    @staticmethod
    # 定义函数 `_insert_event`。
    def _insert_event(
        # 声明参数数据库连接及其预期类型。
        connection: sqlite3.Connection,
        # 声明参数运行标识及其预期类型。
        run_id: str,
        # 声明参数`event_type`及其预期类型。
        event_type: str,
        # 声明参数事件载荷及其预期类型。
        payload: dict[str, Any] | None = None,
    # 空值 `None`。
    ) -> None:
        # 执行指定的数据库语句或工具逻辑。
        connection.execute(
            # 本行定义的文本。
            "INSERT INTO events(run_id, event_type, payload_json, created_at) VALUES (?, ?, ?, ?)",
            # 构造有序元组。
            (run_id, event_type, _json(payload or {}), _now()),
        # 结束当前参数列表或数据容器，回到外层表达式。
        )

    # 定义函数 `create_run`。
    def create_run(self, run_id: str, state: dict[str, Any]) -> None:
        # 将调用 `_now`保存到 `now`。
        now = _now()
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 执行指定的数据库语句或工具逻辑。
            connection.execute(
                # 本行定义的文本。
                "INSERT INTO runs(run_id, status, state_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                # 构造有序元组。
                (run_id, state["status"], _json(state), now, now),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 调用 `_insert_event`。
            self._insert_event(connection, run_id, "run_created", {
                # 在当前字典中设置循环：从运行状态取循环。
                "loop": state["loop"],
                # 在当前字典中设置执行状态：从运行状态取执行状态。
                "status": state["status"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            })

    # 定义函数 `save_checkpoint`，写入恢复时需要的执行状态。
    def save_checkpoint(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数运行标识及其预期类型。
        run_id: str,
        # 声明参数运行状态及其预期类型。
        state: dict[str, Any],
        # 声明参数执行状态及其预期类型。
        status: str,
        # 声明参数`event_type`及其预期类型。
        event_type: str,
        # 声明参数事件载荷及其预期类型。
        payload: dict[str, Any] | None = None,
    # 空值 `None`。
    ) -> None:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 将执行指定的数据库语句或工具逻辑保存到 `cursor`。
            cursor = connection.execute(
                # 本行定义的文本。
                "UPDATE runs SET status = ?, state_json = ?, updated_at = ? WHERE run_id = ?",
                # 构造有序元组。
                (status, _json(state), _now(), run_id),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 只有满足 `cursor.rowcount != 1` 才进入此分支。
            if cursor.rowcount != 1:
                # 调用 `KeyError`。
                raise KeyError(f"Run 不存在：{run_id}")
            # 调用 `_insert_event`。
            self._insert_event(connection, run_id, event_type, payload)

    # 定义函数 `record_event`。
    def record_event(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数运行标识及其预期类型。
        run_id: str,
        # 声明参数`event_type`及其预期类型。
        event_type: str,
        # 声明参数事件载荷及其预期类型。
        payload: dict[str, Any] | None = None,
    # 空值 `None`。
    ) -> None:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 调用 `_insert_event`。
            self._insert_event(connection, run_id, event_type, payload)

    # 定义函数 `get_run`。
    def get_run(self, run_id: str) -> dict[str, Any] | None:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 将调用 `fetchone`保存到 `row`。
            row = connection.execute(
                # 本行定义的文本。
                "SELECT run_id, status, state_json, created_at, updated_at FROM runs WHERE run_id = ?",
                # 构造有序元组。
                (run_id,),
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            ).fetchone()
        # 只有满足 `row is None` 才进入此分支。
        if row is None:
            # 向调用方返回空值 `None`。
            return None
        # 向调用方返回按下列键值组装字典。
        return {
            # 在当前字典中设置运行标识：从`row`取运行标识。
            "run_id": row["run_id"],
            # 在当前字典中设置执行状态：从`row`取执行状态。
            "status": row["status"],
            # 在当前字典中设置运行状态：把 JSON 文本解码为 Python 数据。
            "state": json.loads(row["state_json"]),
            # 在当前字典中设置`created_at`：从`row`取`created_at`。
            "created_at": row["created_at"],
            # 在当前字典中设置`updated_at`：从`row`取`updated_at`。
            "updated_at": row["updated_at"],
        # 结束当前参数列表或数据容器，回到外层表达式。
        }

    # 定义函数 `get_events`。
    def get_events(self, run_id: str) -> list[dict[str, Any]]:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 将调用 `fetchall`保存到 `rows`。
            rows = connection.execute(
                # 本行定义的文本。
                "SELECT seq, event_type, payload_json, created_at FROM events WHERE run_id = ? ORDER BY seq",
                # 构造有序元组。
                (run_id,),
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            ).fetchall()
        # 向调用方返回遍历来源并按表达式提取所需数据。
        return [
            # 按下列键值组装字典。
            {
                # 在当前字典中设置`seq`：从`row`取`seq`。
                "seq": row["seq"],
                # 在当前字典中设置`type`：从`row`取`event_type`。
                "type": row["event_type"],
                # 在当前字典中设置事件载荷：把 JSON 文本解码为 Python 数据。
                "payload": json.loads(row["payload_json"]),
                # 在当前字典中设置`created_at`：从`row`取`created_at`。
                "created_at": row["created_at"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            }
            # 为前面的推导表达式逐项提供输入。
            for row in rows
        # 结束当前参数列表或数据容器，回到外层表达式。
        ]

    # 定义函数 `set_decision`。
    def set_decision(self, run_id: str, invocation_id: str, verdict: str) -> None:
        # 只有满足 `verdict not in {'approved', 'rejected'}` 才进入此分支。
        if verdict not in {"approved", "rejected"}:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError("审批结果只能是 approved 或 rejected")
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 只有满足 `connection.execute('SELECT 1 FROM runs WHERE run_id = ?', (run_id,)).fetchone() is None` 才进入此分支。
            if connection.execute(
                # 文本 `SELECT 1 FROM runs WHERE run_id = ?`。
                "SELECT 1 FROM runs WHERE run_id = ?", (run_id,)
            # 空值 `None`。
            ).fetchone() is None:
                # 调用 `KeyError`。
                raise KeyError(f"Run 不存在：{run_id}")
            # 只有满足 `connection.execute('SELECT 1 FROM decisions WHERE invocation_id = ?', (invocation_id,)).fetchone()` 才进入此分支。
            if connection.execute(
                # 本行定义的文本。
                "SELECT 1 FROM decisions WHERE invocation_id = ?", (invocation_id,)
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            ).fetchone():
                # 报告参数、保存的状态或配置不符合预期。
                raise ValueError("这个工具调用已经提交过审批结果")
            # 执行指定的数据库语句或工具逻辑。
            connection.execute(
                # 本行定义的文本。
                "INSERT INTO decisions(invocation_id, run_id, verdict, created_at) VALUES (?, ?, ?, ?)",
                # 构造有序元组。
                (invocation_id, run_id, verdict, _now()),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 调用 `_insert_event`。
            self._insert_event(connection, run_id, "approval_decided", {
                # 在当前字典中设置工具执行标识：工具执行标识。
                "invocation_id": invocation_id,
                # 在当前字典中设置审批结论：审批结论。
                "verdict": verdict,
            # 结束当前参数列表或数据容器，回到外层表达式。
            })

    # 定义函数 `get_decision`。
    def get_decision(self, invocation_id: str) -> str | None:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 将调用 `fetchone`保存到 `row`。
            row = connection.execute(
                # 本行定义的文本。
                "SELECT verdict FROM decisions WHERE invocation_id = ?",
                # 构造有序元组。
                (invocation_id,),
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            ).fetchone()
        # 向调用方返回`row['verdict'] if row else None`。
        return row["verdict"] if row else None

    # 定义函数 `get_effect`。
    def get_effect(self, invocation_id: str) -> dict[str, Any] | None:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 将调用 `fetchone`保存到 `row`。
            row = connection.execute(
                # 本行定义的文本。
                "SELECT run_id, tool_name, result_json FROM effects WHERE invocation_id = ?",
                # 构造有序元组。
                (invocation_id,),
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            ).fetchone()
        # 只有满足 `row is None` 才进入此分支。
        if row is None:
            # 向调用方返回空值 `None`。
            return None
        # 向调用方返回按下列键值组装字典。
        return {
            # 在当前字典中设置运行标识：从`row`取运行标识。
            "run_id": row["run_id"],
            # 在当前字典中设置工具名称：从`row`取工具名称。
            "tool_name": row["tool_name"],
            # 在当前字典中设置结果：把 JSON 文本解码为 Python 数据。
            "result": json.loads(row["result_json"]),
        # 结束当前参数列表或数据容器，回到外层表达式。
        }

    # 定义函数 `save_effect`。
    def save_effect(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数运行标识及其预期类型。
        run_id: str,
        # 声明参数工具执行标识及其预期类型。
        invocation_id: str,
        # 声明参数工具名称及其预期类型。
        tool_name: str,
        # 声明参数结果及其预期类型。
        result: dict[str, Any],
    # 从`dict`取构造有序元组。
    ) -> dict[str, Any]:
        # 进入资源使用范围：调用 `_connection`。
        with self._connection() as connection:
            # 执行指定的数据库语句或工具逻辑。
            connection.execute(
                # 本行定义的文本。
                "INSERT OR IGNORE INTO effects(invocation_id, run_id, tool_name, result_json, created_at) VALUES (?, ?, ?, ?, ?)",
                # 构造有序元组。
                (invocation_id, run_id, tool_name, _json(result), _now()),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 将调用 `fetchone`保存到 `row`。
            row = connection.execute(
                # 本行定义的文本。
                "SELECT run_id, tool_name, result_json FROM effects WHERE invocation_id = ?",
                # 构造有序元组。
                (invocation_id,),
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            ).fetchone()
        # 只有满足 `row['run_id'] != run_id or row['tool_name'] != tool_name` 才进入此分支。
        if row["run_id"] != run_id or row["tool_name"] != tool_name:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError("invocation_id 已绑定到其他工具调用")
        # 向调用方返回按下列键值组装字典。
        return {
            # 在当前字典中设置运行标识：从`row`取运行标识。
            "run_id": row["run_id"],
            # 在当前字典中设置工具名称：从`row`取工具名称。
            "tool_name": row["tool_name"],
            # 在当前字典中设置结果：把 JSON 文本解码为 Python 数据。
            "result": json.loads(row["result_json"]),
        # 结束当前参数列表或数据容器，回到外层表达式。
        }
