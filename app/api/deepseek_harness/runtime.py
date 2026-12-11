"""Plugin composition, a minimal AgentLoop and a deterministic model adapter."""

from functools import lru_cache
from pathlib import Path
from time import perf_counter
from typing import Any
from uuid import uuid4

from .context import Context, PluginContext, PluginManager
from .session import Session, SessionStore
from .tools import OneShotApproval, ToolDefinition, ToolRegistry, ToolRuntime

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = PROJECT_ROOT / ".tmp" / "deepseek-harness-demo"
REPORT_ROOT = DATA_ROOT / "reports"


class FakeLLM:
    """Deterministic adapter: makes the runtime flow observable without an API key."""

    async def complete(
        self, messages: list[dict[str, Any]], tool_schemas: list[dict[str, Any]]
    ) -> dict[str, Any]:
        tool_results = {
            message["name"]: message
            for message in messages
            if message["role"] == "tool"
        }

        if "read_sales_data" not in tool_results:
            return {
                "content": "",
                "tool_calls": [{
                    "id": uuid4().hex,
                    "name": "read_sales_data",
                    "args": {},
                }],
            }

        if "write_report" not in tool_results:
            sales = tool_results["read_sales_data"]["content"]
            report = (
                "# 本周销售分析\n\n"
                "## 证据\n"
                f"{sales}\n\n"
                "## 建议\n"
                "优先检查重点商品的流量、转化率和库存情况，再决定是否调整价格。\n"
            )
            return {
                "content": "",
                "tool_calls": [{
                    "id": uuid4().hex,
                    "name": "write_report",
                    "args": {"content": report},
                }],
            }

        write_result = tool_results["write_report"]
        if write_result["is_error"]:
            return {
                "content": "销售分析已经完成，但报告写入未执行。原因：" + write_result["content"],
                "tool_calls": [],
            }

        return {
            "content": "销售分析已经完成，报告已写入本地学习目录。" + write_result["content"],
            "tool_calls": [],
        }


class AgentLoop:
    """The driver owns the model -> tool -> model execution cycle."""

    def __init__(
        self,
        llm: FakeLLM,
        tools: ToolRegistry,
        tool_runtime: ToolRuntime,
        events: Any,
        max_steps: int = 8,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.tool_runtime = tool_runtime
        self.events = events
        self.max_steps = max_steps

    def _snapshot(self, session: Session, status: str) -> dict[str, Any]:
        assistant_messages = [
            message for message in session.derive_messages()
            if message["role"] == "assistant" and message["content"]
        ]
        pending = session.pending_tool_calls()
        return {
            "session_id": session.session_id,
            "status": status,
            "reply": assistant_messages[-1]["content"] if assistant_messages else "",
            "pending_approval": pending[0] if status == "waiting_approval" and pending else None,
            "messages": session.derive_messages(),
            "events": session.events,
        }

    async def run(self, session: Session) -> dict[str, Any]:
        self.events.emit("agent/turn-start", {"session_id": session.session_id})

        for step in range(1, self.max_steps + 1):
            session.append("step/start", {"step": step})
            self.events.emit(
                "agent/step-start",
                {"session_id": session.session_id, "step": step},
            )

            pending = session.pending_tool_calls()
            if not pending:
                response = await self.llm.complete(
                    session.derive_messages(),
                    self.tools.schemas(),
                )
                tool_calls = response.get("tool_calls", [])
                if tool_calls:
                    session.append(
                        "assistant/message",
                        {"content": response.get("content", ""), "tool_calls": tool_calls},
                    )
                    for call in tool_calls:
                        session.append("tool/call", call)
                    pending = session.pending_tool_calls()
                else:
                    session.append(
                        "assistant/message",
                        {"content": response.get("content", ""), "tool_calls": []},
                    )
                    session.append("step/end", {"step": step})
                    session.append("turn/end", {"status": "completed"})
                    self.events.emit(
                        "agent/turn-end",
                        {"session_id": session.session_id, "status": "completed"},
                    )
                    return self._snapshot(session, "completed")

            for call in pending:
                outcome = await self.tool_runtime.execute(call)
                if outcome["status"] == "approval_required":
                    session.append("approval/requested", {
                        "tool_call_id": call["id"],
                        "name": call["name"],
                        "reason": outcome["content"],
                    })
                    session.append("step/paused", {"step": step})
                    return self._snapshot(session, "waiting_approval")

                session.append("tool/result", outcome)
                self.events.emit("agent/tool-result", outcome)

            session.append("step/end", {"step": step})

        session.append("turn/end", {"status": "max_steps"})
        return self._snapshot(session, "max_steps")


class AgentRegistry:
    """Public Agent-facing service; a driver plugin supplies the loop implementation."""

    def __init__(
        self,
        sessions: SessionStore,
        approvals: OneShotApproval,
        events: Any,
    ) -> None:
        self.sessions = sessions
        self.approvals = approvals
        self.events = events
        self._loop: AgentLoop | None = None

    def register_loop(self, loop: AgentLoop):
        if self._loop is not None:
            raise RuntimeError("AgentLoop driver 已经注册")

        self._loop = loop

        def dispose() -> None:
            if self._loop is loop:
                self._loop = None

        return dispose

    def _driver(self) -> AgentLoop:
        if self._loop is None:
            raise RuntimeError("没有可用的 AgentLoop driver")
        return self._loop

    async def run(self, query: str) -> dict[str, Any]:
        session = self.sessions.create()
        session.append("turn/start", {"source": "user"})
        session.append("user/message", {"content": query})
        self.events.emit("agent/created", {"session_id": session.session_id})
        return await self._driver().run(session)

    async def approve(self, session_id: str, approve: bool) -> dict[str, Any]:
        session = self.sessions.open(session_id)
        pending = session.pending_tool_calls()
        if not pending:
            raise ValueError("当前 Session 没有等待审批的工具调用")

        call = pending[0]
        session.append("approval/decided", {
            "tool_call_id": call["id"],
            "decision": "approve" if approve else "reject",
        })

        if approve:
            self.approvals.grant(call["id"])
        else:
            session.append("tool/result", {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": "用户拒绝了这次写操作。",
                "status": "rejected",
                "is_error": True,
            })

        return await self._driver().run(session)

    def inspect(self, session_id: str) -> dict[str, Any]:
        return self.sessions.open(session_id).to_dict()


class SessionPlugin:
    name = "session-jsonl"
    requires: tuple[str, ...] = ()

    def apply(self, ctx: PluginContext) -> None:
        ctx.provide("sessions", SessionStore(DATA_ROOT / "sessions"))


class ModelPlugin:
    name = "fake-llm-provider"
    requires: tuple[str, ...] = ()

    def apply(self, ctx: PluginContext) -> None:
        ctx.provide("llm", FakeLLM())


class ToolsPlugin:
    name = "tool-registry"
    requires: tuple[str, ...] = ()

    def apply(self, ctx: PluginContext) -> None:
        def read_sales_data(_: dict[str, Any]) -> str:
            return (
                "本周销售额 9.2 万元，环比下降 18%；商品 A 销量下降 25%，"
                "商品 B 出现库存不足。以上均为 Demo 模拟数据。"
            )

        def write_report(args: dict[str, Any]) -> str:
            REPORT_ROOT.mkdir(parents=True, exist_ok=True)
            report_path = REPORT_ROOT / f"{uuid4().hex}.md"
            report_path.write_text(args["content"], encoding="utf-8")
            relative_path = report_path.relative_to(PROJECT_ROOT)
            return f"报告路径：{relative_path}"

        registry = ToolRegistry()
        registry.register(ToolDefinition(
            name="read_sales_data",
            description="读取本 Demo 内置的模拟销售数据。",
            effect="read",
            handler=read_sales_data,
            parameters={"type": "object", "properties": {}},
        ))
        registry.register(ToolDefinition(
            name="write_report",
            description="把分析报告写入本地学习目录；这是写操作，需要审批。",
            effect="write",
            handler=write_report,
            parameters={
                "type": "object",
                "properties": {"content": {"type": "string"}},
                "required": ["content"],
            },
        ))
        ctx.provide("tools", registry)
        ctx.provide("tool_runtime", ToolRuntime(registry, ctx.events))


class ApprovalPlugin:
    name = "one-shot-approval"
    requires = ("tool_runtime", "tools")

    def apply(self, ctx: PluginContext) -> None:
        approvals = OneShotApproval()
        ctx.provide("approval", approvals)

        async def approval_gate(decision: dict[str, Any], next_: Any) -> Any:
            definition = decision["definition"]
            call = decision["call"]
            if definition.effect == "write" and not approvals.consume(call["id"]):
                return {
                    **decision,
                    "allowed": False,
                    "needs_approval": True,
                    "reason": "该工具会产生写入副作用，需要对这一次调用单独审批。",
                }
            return await next_(decision)

        ctx.on_waterfall("tools/pre-execute", approval_gate)


class ToolMetricsPlugin:
    name = "tool-metrics"
    requires = ("tool_runtime",)

    def apply(self, ctx: PluginContext) -> None:
        metrics: list[dict[str, Any]] = []

        async def measure(payload: dict[str, Any], next_: Any) -> Any:
            started = perf_counter()
            outcome = await next_(payload)
            duration_ms = round((perf_counter() - started) * 1000, 2)
            outcome["duration_ms"] = duration_ms
            metrics.append({
                "tool": payload["definition"].name,
                "duration_ms": duration_ms,
                "status": outcome["status"],
            })
            return outcome

        ctx.on_waterfall("tools/execute", measure)
        ctx.provide("tool_metrics", metrics)


class AgentApiPlugin:
    """Provides the public Agent Registry, without choosing a driver."""

    name = "agent-api"
    requires = ("sessions", "approval")

    def apply(self, ctx: PluginContext) -> None:
        agents = AgentRegistry(
            sessions=ctx.require("sessions"),
            approvals=ctx.require("approval"),
            events=ctx.events,
        )
        ctx.provide("agents", agents)


class AgentLoopPlugin:
    """Provides the default loop implementation to the Agent Registry."""

    name = "agent-loop-driver"
    requires = ("agents", "llm", "tools", "tool_runtime")

    def apply(self, ctx: PluginContext) -> None:
        loop = AgentLoop(
            llm=ctx.require("llm"),
            tools=ctx.require("tools"),
            tool_runtime=ctx.require("tool_runtime"),
            events=ctx.events,
        )
        agents: AgentRegistry = ctx.require("agents")
        ctx.effect(agents.register_loop(loop))


class HarnessRuntime:
    def __init__(self, context: Context, manager: PluginManager) -> None:
        self.context = context
        self.manager = manager

    def service(self, key: str) -> Any:
        if key not in self.context.services:
            raise RuntimeError(f"Harness 服务不存在：{key}")
        return self.context.services[key]

    def dispose(self) -> None:
        self.manager.dispose()


def build_runtime() -> HarnessRuntime:
    context = Context()
    manager = PluginManager(context)

    # Deliberately shuffled: PluginManager resolves dependencies from services.
    manager.mount([
        AgentLoopPlugin(),
        AgentApiPlugin(),
        ApprovalPlugin(),
        ToolMetricsPlugin(),
        ToolsPlugin(),
        ModelPlugin(),
        SessionPlugin(),
    ])
    return HarnessRuntime(context, manager)


@lru_cache(maxsize=1)
def get_runtime() -> HarnessRuntime:
    return build_runtime()
