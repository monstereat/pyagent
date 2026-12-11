"""Pluggable Loop + Host/Core boundary inspired by Agnes Harness."""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage

from app.api.langchain.deepseek import get_deepseek_model
from .store import RunStore
from .tools import ToolRegistry, ToolRuntime, register_demo_tools

LOOP_ID = "agnes.workflow-demo"
LOOP_VERSION = "0.1.0"


@dataclass
class LoopContext:
    """Narrow ports supplied by Core; a Loop does not own persistence or tool permissions."""

    run_id: str
    model: Any
    _store: RunStore
    tools: ToolRuntime

    def emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        self._store.record_event(self.run_id, event_type, payload)

    def checkpoint(
        self,
        state: dict[str, Any],
        status: str,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self._store.save_checkpoint(self.run_id, state, status, event_type, payload)

    def execute_tool(
        self,
        invocation_id: str,
        name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        return self.tools.execute(self.run_id, invocation_id, name, args)


class AgnesWorkflowLoop:
    """A deterministic business workflow: collect evidence -> draft -> approved publish."""

    async def step(self, ctx: LoopContext, state: dict[str, Any]) -> str:
        index = state["index"]
        data = state["data"]

        if index == 0:
            ctx.emit("stage_started", {"stage": "collect_evidence"})
            result = ctx.execute_tool(
                invocation_id=f'{ctx.run_id}:lookup:v1',
                name="lookup_business_context",
                args={"query": state["query"]},
            )
            if result["status"] != "completed":
                raise RuntimeError(f"读取模拟业务数据失败：{result}")
            data["evidence"] = result["result"]
            state["index"] = 1
            ctx.checkpoint(state, "running", "stage_completed", {
                "stage": "collect_evidence",
            })
            return "running"

        if index == 1:
            ctx.emit("stage_started", {"stage": "draft_analysis"})
            evidence = json.dumps(data["evidence"], ensure_ascii=False)
            response = await ctx.model.ainvoke([
                SystemMessage(content=(
                    "你是企业业务分析师。只依据给定的模拟证据分析，不要编造数据。"
                    "区分已知事实、可能原因和待验证假设。用简洁中文输出：结论、证据、原因判断、"
                    "建议动作、风险与待验证事项。不要执行任何真实业务操作。"
                )),
                HumanMessage(content=(
                    f"用户问题：{state['query']}\n"
                    f"模拟证据：{evidence}\n"
                    "请生成一份可供人工审核的分析报告。"
                )),
            ])
            content = response.content
            if isinstance(content, list):
                draft = "\n".join(
                    str(item.get("text", ""))
                    for item in content
                    if isinstance(item, dict) and item.get("type") == "text"
                )
            else:
                draft = str(content)
            if not draft.strip():
                raise RuntimeError("模型没有生成报告内容")
            data["draft"] = draft[:20000]
            state["index"] = 2
            ctx.checkpoint(state, "running", "stage_completed", {
                "stage": "draft_analysis",
                "draft_characters": len(data["draft"]),
            })
            return "running"

        if index == 2:
            pending = state.get("pending_tool_call")
            if pending is None:
                pending = {
                    "invocation_id": f"{ctx.run_id}:publish:v1",
                    "name": "publish_report",
                    "args": {"content": data["draft"]},
                }
                state["pending_tool_call"] = pending
                # Persist the exact invocation before asking for approval or dispatching it.
                ctx.checkpoint(state, "running", "tool_call_prepared", {
                    "invocation_id": pending["invocation_id"],
                    "tool": pending["name"],
                })

            result = ctx.execute_tool(
                invocation_id=pending["invocation_id"],
                name=pending["name"],
                args=pending["args"],
            )
            if result["status"] == "approval_required":
                state["status"] = "waiting_approval"
                ctx.checkpoint(state, "waiting_approval", "run_parked", {
                    "invocation_id": pending["invocation_id"],
                    "tool": pending["name"],
                    "reason": "human_approval_required",
                })
                return "parked"
            if result["status"] == "rejected":
                state["status"] = "cancelled"
                state["pending_tool_call"] = None
                ctx.checkpoint(state, "cancelled", "run_cancelled", {
                    "reason": "tool_approval_rejected",
                })
                return "cancelled"
            if result["status"] != "completed":
                raise RuntimeError(f"报告发布未执行：{result}")

            data["published"] = result["result"]
            state["pending_tool_call"] = None
            state["index"] = 3
            ctx.checkpoint(state, "running", "stage_completed", {
                "stage": "publish_report",
                "path": result["result"]["path"],
            })
            return "running"

        if index == 3:
            state["status"] = "completed"
            ctx.checkpoint(state, "completed", "run_completed", {
                "report": data.get("published"),
            })
            return "completed"

        raise RuntimeError(f"未知 Workflow 阶段：{index}")


LoopFactory = Callable[[], AgnesWorkflowLoop]


class LoopRegistry:
    """Provider registry: Host selects a Loop by its pinned id and version."""

    def __init__(self):
        self._factories: dict[tuple[str, str], LoopFactory] = {}

    def register(self, loop_id: str, version: str, factory: LoopFactory) -> None:
        key = (loop_id, version)
        if key in self._factories:
            raise ValueError(f"Loop 重复注册：{loop_id}@{version}")
        self._factories[key] = factory

    def create(self, loop_id: str, version: str) -> AgnesWorkflowLoop:
        factory = self._factories.get((loop_id, version))
        if factory is None:
            raise ValueError(f"没有注册 Loop：{loop_id}@{version}")
        return factory()


class AgnesDemoPlugin:
    """A tiny plugin that contributes one Loop and two tools to the Host."""

    def install(self, host: AgnesHost) -> None:
        register_demo_tools(host.tool_registry)
        host.loop_registry.register(LOOP_ID, LOOP_VERSION, AgnesWorkflowLoop)


class AgnesCore:
    """Core coordinator: checkpointing, event facts, tool runtime and resume authority."""

    def __init__(
        self,
        store: RunStore,
        loops: LoopRegistry,
        tools: ToolRuntime,
        model_factory: Callable[[], Any] = get_deepseek_model,
    ):
        self.store = store
        self.loops = loops
        self.tools = tools
        self.model_factory = model_factory

    def get_run(self, run_id: str) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        return {**record, "events": self.store.get_events(run_id)}

    async def start(self, query: str) -> dict[str, Any]:
        model = self.model_factory()
        run_id = uuid.uuid4().hex
        state = {
            "loop": {"id": LOOP_ID, "version": LOOP_VERSION},
            "query": query,
            "index": 0,
            "data": {},
            "pending_tool_call": None,
            "status": "running",
        }
        self.store.create_run(run_id, state)
        return await self.advance(run_id, model=model)

    async def advance(self, run_id: str, model: Any | None = None) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        state = record["state"]

        if record["status"] in {"completed", "cancelled"}:
            return self.get_run(run_id)

        if record["status"] == "waiting_approval":
            pending = state.get("pending_tool_call")
            verdict = self.store.get_decision(pending["invocation_id"]) if pending else None
            if verdict is None:
                return self.get_run(run_id)
            if verdict == "rejected":
                state["status"] = "cancelled"
                state["pending_tool_call"] = None
                self.store.save_checkpoint(run_id, state, "cancelled", "approval_rejected_recovered")
                return self.get_run(run_id)
            state["status"] = "running"
            self.store.save_checkpoint(run_id, state, "running", "approval_recovered")

        # Only the drafting stage needs a model; approval recovery and tool dispatch do not.
        if model is None and state["index"] == 1:
            model = self.model_factory()
        loop_info = state["loop"]
        driver = self.loops.create(loop_info["id"], loop_info["version"])
        context = LoopContext(
            run_id=run_id,
            model=model,
            _store=self.store,
            tools=self.tools,
        )

        try:
            for _ in range(8):
                outcome = await driver.step(context, state)
                if outcome != "running":
                    break
        except Exception as exc:
            state["status"] = "failed"
            state["error"] = f"{type(exc).__name__}: {exc}"
            context.checkpoint(state, "failed", "run_failed", {
                "error": state["error"],
                "stage_index": state["index"],
            })

        return self.get_run(run_id)

    async def approve(self, run_id: str, approve: bool) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        state = record["state"]
        pending = state.get("pending_tool_call")
        if record["status"] != "waiting_approval" or not pending:
            raise ValueError("这个 Run 当前没有待审批的工具调用")

        verdict = "approved" if approve else "rejected"
        self.store.set_decision(run_id, pending["invocation_id"], verdict)

        if not approve:
            state["status"] = "cancelled"
            state["pending_tool_call"] = None
            self.store.save_checkpoint(run_id, state, "cancelled", "approval_rejected")
            return self.get_run(run_id)

        state["status"] = "running"
        self.store.save_checkpoint(run_id, state, "running", "approval_accepted", {
            "invocation_id": pending["invocation_id"],
        })
        return await self.advance(run_id)

    async def resume(self, run_id: str) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        if record["status"] not in {"failed", "running", "waiting_approval"}:
            raise ValueError("只有运行中、失败或待审批的 Run 可以恢复")
        state = record["state"]
        if record["status"] == "waiting_approval":
            pending = state.get("pending_tool_call")
            verdict = self.store.get_decision(pending["invocation_id"]) if pending else None
            if verdict is None:
                raise ValueError("该 Run 正在等待审批，请先提交 approve 或 reject")
        state["status"] = "running"
        state.pop("error", None)
        self.store.save_checkpoint(run_id, state, "running", "resume_requested")
        return await self.advance(run_id)


class AgnesHost:
    """Composition root: install plugins, then give Core the assembled capabilities."""

    def __init__(self, model_factory: Callable[[], Any] = get_deepseek_model):
        self.store = RunStore()
        self.tool_registry = ToolRegistry()
        self.loop_registry = LoopRegistry()
        AgnesDemoPlugin().install(self)
        self.tool_runtime = ToolRuntime(self.tool_registry, self.store)
        self.core = AgnesCore(
            store=self.store,
            loops=self.loop_registry,
            tools=self.tool_runtime,
            model_factory=model_factory,
        )
