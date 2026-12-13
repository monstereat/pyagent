"""先读 AgnesWorkflowLoop.step，看一份报告有哪些步骤。想知道暂停后怎么继续，再读 AgnesCore.advance。"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any, Callable

from langchain_core.messages import HumanMessage, SystemMessage

from app.api.langchain.deepseek import get_deepseek_model
from .store import (
    GRANT_ONCE,
    GRANT_PERMANENT,
    GRANT_REJECTED,
    GRANT_SESSION,
    LedgerIntegrityError,
    RunStore,
)
from .tools import (
    ToolRegistry,
    ToolRuntime,
    ToolRuntimeExecution,
    register_demo_tools,
)

LOOP_ID = "agnes.workflow-demo"
LOOP_VERSION = "0.2.0"
CHECKPOINT_CODEC = "agnes-workflow-v1"


# 缺少审批功能时不能假定用户已经同意。
class SeamMissingError(RuntimeError):
    """E_SEAM_MISSING teaching analogue: a required runtime seam is absent."""


# 写草稿这一步只需要拿到文字，模型返回格式的差异留在这里处理。
class ModelPort:
    """Narrow model port handed to the Loop; the Loop never owns the adapter."""

    def __init__(self, model: Any):
        self._model = model

    # 虽然名字叫 stream，这里等完整回答回来后才交给下一步。
    async def stream(self, messages: list[Any]) -> str:
        response = await self._model.ainvoke(messages)
        content = response.content
        if isinstance(content, list):
            return "\n".join(
                str(item.get("text", ""))
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            )
        return str(content)


# 把人的选择和待发布的那份报告对应起来。
class ApprovalSeam:
    """Replaceable approval provider; the default is backed by the ledger's
    decision register. Permanent/session grants bind to the tool definition
    digest so a changed definition invalidates them."""

    def __init__(self, store: RunStore, registry: ToolRegistry):
        self._store = store
        self._registry = registry

    # 一起记下当时的权限规则，方便执行前检查规则有没有变。
    def record(
        self,
        run_id: str,
        invocation_id: str,
        grant: str,
        tool_name: str,
    ) -> dict[str, Any]:
        spec = self._registry.resolve(tool_name)
        digest = spec.digest() if spec else None
        return self._store.set_decision(run_id, invocation_id, grant, digest)


@dataclass
# 把这一步需要的模型、工具和存档能力放在一起。
class LoopContext:
    """Narrow ports supplied by Core; a Loop does not own persistence or tool
    permissions."""

    run_id: str
    model: ModelPort
    _store: RunStore
    tools: ToolRuntime

    # 记录刚才发生了什么，方便在 Swagger 里追过程。
    def emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        self._store.record_event(self.run_id, event_type, payload)

    # 记下做到哪一步以及手上有哪些资料。中途断掉时靠它继续。
    def checkpoint(
        self,
        state: dict[str, Any],
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        self._store.save_checkpoint(self.run_id, state, "running", event_type, payload)

    # 工作流提出请求，是否需要审批由 tools.py 判断。
    def execute_tool(
        self,
        invocation_id: str,
        name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        return self.tools.execute({
            "invocation_id": invocation_id,
            "run_id": self.run_id,
            "name": name,
            "args": args,
        })


# 一份周报只走下面四步。每做完一步，就把下一步的编号记到 state 里。
class AgnesWorkflowLoop:
    async def step(self, ctx: LoopContext, state: dict[str, Any]) -> str:
        match state["index"]:
            case 0:
                return self._collect_evidence(ctx, state)
            case 1:
                return await self._write_draft(ctx, state)
            case 2:
                return self._publish(ctx, state)
            case 3:
                # 交给 AgnesCore 确认有没有发布记录。
                ctx.emit("turn_ending", {"report": state["data"].get("published")})
                return "turn-ended"
            case _:
                raise RuntimeError(f"未知 Workflow 阶段：{state['index']}")

    # 先查店铺数据，下一步写报告时才有依据。
    def _collect_evidence(self, ctx: LoopContext, state: dict) -> str:
        data = state["data"]
        ctx.emit("stage_started", {"stage": "collect_evidence"})
        result = ctx.execute_tool(
            invocation_id=f"{ctx.run_id}:lookup:v1",
            name="lookup_business_context",
            args={"query": state["query"]},
        )
        if result["status"] != "completed":
            raise RuntimeError(f"读取模拟业务数据失败：{result}")
        data["evidence"] = result["result"]
        state["index"] = 1
        ctx.checkpoint(state, "stage_completed", {"stage": "collect_evidence"})
        return "running"

    # 只有这一步需要模型。把证据和问题一起交给它，写好草稿就保存进度。
    async def _write_draft(self, ctx: LoopContext, state: dict) -> str:
        data = state["data"]
        ctx.emit("stage_started", {"stage": "draft_analysis"})
        evidence = json.dumps(data["evidence"], ensure_ascii=False)
        draft = await ctx.model.stream([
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
        if not draft.strip():
            raise RuntimeError("模型没有生成报告内容")
        data["draft"] = draft[:20000]
        state["index"] = 2
        ctx.checkpoint(state, "stage_completed", {
            "stage": "draft_analysis",
            "draft_characters": len(data["draft"]),
        })
        return "running"

    # 第一次到这里先保存待审稿。审批后再到这里，直接取回同一份稿子。
    def _publish(self, ctx: LoopContext, state: dict) -> str:
        data = state["data"]
        pending = state.get("pending_tool_call")
        if pending is None:
            pending = {
                "invocation_id": f"{ctx.run_id}:publish:v1",
                "name": "publish_report",
                "args": {"content": data["draft"]},
            }
            state["pending_tool_call"] = pending
            ctx.checkpoint(state, "tool_call_prepared", {
                "invocation_id": pending["invocation_id"],
                "tool": pending["name"],
            })

        result = ctx.execute_tool(
            pending["invocation_id"], pending["name"], pending["args"]
        )
        if result["status"] == "approval_required":
            state["park_reason"] = "approval"
            return "parked"
        if result["status"] in {"rejected", "denied"}:
            state["pending_tool_call"] = None
            state["cancel_reason"] = result.get("reason") or "tool_rejected"
            return "cancelled"
        # 分不清文件有没有写成时，先让人核实，避免重复发布。
        if result["status"] in {"reconciliation_required", "unknown"}:
            state["park_reason"] = "reconciliation"
            return "parked"
        if result["status"] != "completed":
            raise RuntimeError(f"报告发布未执行：{result}")

        data["published"] = result["result"]
        state["pending_tool_call"] = None
        state["index"] = 3
        ctx.checkpoint(state, "stage_completed", {
            "stage": "publish_report",
            "path": result["result"].get("path"),
        })
        return "running"


LoopFactory = Callable[[], AgnesWorkflowLoop]


# 一份未完成的报告应该继续使用创建它时那一版流程。
class LoopRegistry:
    """Provider registry: Host selects a Loop by pinned id/version/codec and
    records its checkpoint mode."""

    def __init__(self):
        self._entries: dict[tuple[str, str], tuple[LoopFactory, str]] = {}

    # 同名同版本只能登记一次，避免恢复时选错流程。
    def register(
        self,
        loop_id: str,
        version: str,
        factory: LoopFactory,
        checkpoint_mode: str = "ledger",
    ) -> None:
        if checkpoint_mode not in {"ledger", "driver"}:
            raise ValueError(f"非法 checkpointMode：{checkpoint_mode}")
        key = (loop_id, version)
        if key in self._entries:
            raise ValueError(f"Loop 重复注册：{loop_id}@{version}")
        self._entries[key] = (factory, checkpoint_mode)

    # 按当时保存的名字和版本找回原来的做法。
    def create(self, loop_id: str, version: str) -> AgnesWorkflowLoop:
        entry = self._entries.get((loop_id, version))
        if entry is None:
            raise ValueError(f"没有注册 Loop：{loop_id}@{version}")
        return entry[0]()

    # 查这一版流程约定怎样保存进度。
    def checkpoint_mode(self, loop_id: str, version: str) -> str:
        entry = self._entries.get((loop_id, version))
        if entry is None:
            raise ValueError(f"没有注册 Loop：{loop_id}@{version}")
        return entry[1]


# 把销售报告所需的步骤和工具交给宿主。
class AgnesDemoPlugin:
    """A tiny plugin that contributes one Loop and two tools to the Host."""

    def install(self, host: "AgnesHost") -> None:
        register_demo_tools(host.tool_registry)
        host.loop_registry.register(
            LOOP_ID, LOOP_VERSION, AgnesWorkflowLoop, checkpoint_mode="driver"
        )


Verifier = Callable[[dict[str, Any]], str | None]


# 最后只检查有没有发布记录。它不评判分析内容，也不重新打开文件查验。
def default_verifier(state: dict[str, Any]) -> str | None:
    """Stop-gate: the run is only complete if a report was actually published."""
    published = state.get("data", {}).get("published")
    if not published:
        return "报告尚未发布"
    return None


# 工作流负责说下一步做什么。这里负责判断何时暂停、继续或结束。
class AgnesCore:
    """Core coordinator: owns status, the stop-gate, and the required seams."""

    def __init__(
        self,
        store: RunStore,
        loops: LoopRegistry,
        registry: ToolRegistry,
        model_factory: Callable[[], Any] = get_deepseek_model,
        approval: ApprovalSeam | None = None,
        verifier: Verifier | None = None,
    ):
        self.store = store
        self.loops = loops
        self.registry = registry
        self.model_factory = model_factory
        self.approval = approval
        self.verifier = verifier or default_verifier
        self.tool_execution = ToolRuntimeExecution(registry, store)
        self.tool_runtime = ToolRuntime(self.tool_execution)

    # 如果没有接入审批功能，应该在需要它时明确报错。
    def _require_approval(self) -> None:
        if self.approval is None:
            raise SeamMissingError(
                "缺少审批 seam：不能记录审批结果。请先在 Host 装配 ApprovalSeam。"
            )

    # 查询时顺便核对历史记录是否连得起来。integrity_ok 表示这次核对的结果。
    def get_run(self, run_id: str) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        try:
            self.store.verify_integrity(run_id)
            integrity_ok = True
        except LedgerIntegrityError:
            integrity_ok = False
        return {
            **record,
            "integrity_ok": integrity_ok,
            "events": self.store.get_events(run_id),
        }

    # 新报告从第 0 步开始。先记下问题和流程版本，再让 advance 接手。
    async def start(self, query: str) -> dict[str, Any]:
        run_id = uuid.uuid4().hex
        state = {
            "loop": {"id": LOOP_ID, "version": LOOP_VERSION},
            "codec": CHECKPOINT_CODEC,
            "query": query,
            "index": 0,
            "data": {},
            "pending_tool_call": None,
        }
        self.store.create_run(run_id, {**state, "status": "running"})
        model = self.model_factory()
        return await self.advance(run_id, model=model)

    # 第一次运行、审批后继续、故障后重试，都从这里读取上一次的进度。
    async def advance(self, run_id: str, model: Any | None = None) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        state = record["state"]
        status = record["status"]

        # 已经做完或取消的报告，再请求一次也只返回现状。
        if status in {"completed", "blocked", "cancelled"}:
            return self.get_run(run_id)

        # 等人批准时要找到决定，等人核实时要找到核实结果。单纯重试不能跳过这两关。
        if status == "waiting_approval":
            pending = state.get("pending_tool_call")
            if not pending or self.store.get_decision(pending["invocation_id"]) is None:
                return self.get_run(run_id)
        elif status == "waiting_reconciliation":
            if self.store.get_unknown_effects(run_id):
                return self.get_run(run_id)

        # 恢复到写草稿这一步才需要重新准备模型。发布已有草稿用不到它。
        if model is None and state["index"] == 1:
            model = self.model_factory()
        loop_info = state["loop"]
        driver = self.loops.create(loop_info["id"], loop_info["version"])
        context = LoopContext(
            run_id=run_id,
            model=ModelPort(model),
            _store=self.store,
            tools=self.tool_runtime,
        )

        try:
            # 每次只走一步。可以继续就再走一步，需要人处理就把现场存好并返回。
            for _ in range(8):
                outcome = await driver.step(context, state)
                if outcome == "running":
                    continue
                if outcome == "parked":
                    reason = state.get("park_reason") or "approval"
                    parked_status = (
                        "waiting_approval" if reason == "approval"
                        else "waiting_reconciliation"
                    )
                    self.store.save_checkpoint(
                        run_id, state, parked_status, "run_parked", {"reason": reason}
                    )
                    break
                if outcome == "cancelled":
                    self.store.save_checkpoint(
                        run_id, state, "cancelled", "run_cancelled",
                        {"reason": state.get("cancel_reason")},
                    )
                    break
                # 所有步骤走完后，还要确认确实有发布记录，才会显示 completed。
                if outcome == "turn-ended":
                    verdict = self.verifier(state)
                    if verdict is None:
                        self.store.save_checkpoint(
                            run_id, state, "completed", "run_completed",
                            {"report": state.get("data", {}).get("published")},
                        )
                    else:
                        self.store.save_checkpoint(
                            run_id, state, "blocked", "run_blocked", {"reason": verdict}
                        )
                    break
                raise RuntimeError(f"未知 Loop outcome：{outcome}")
        except Exception as exc:
            self.store.save_checkpoint(run_id, state, "failed", "run_failed", {
                "error": f"{type(exc).__name__}: {exc}",
                "stage_index": state["index"],
            })

        return self.get_run(run_id)

    # 先找这份报告尚未执行的发布请求，再把你的决定记到它的编号下。
    async def approve(self, run_id: str, approve: bool, grant: str = GRANT_ONCE) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        state = record["state"]
        pending = state.get("pending_tool_call")
        if record["status"] != "waiting_approval" or not pending:
            raise ValueError("这个 Run 当前没有待审批的工具调用")

        self._require_approval()
        # 拒绝后就结束。只有同意才回到原流程去写文件。
        if not approve:
            self.approval.record(run_id, pending["invocation_id"], GRANT_REJECTED, pending["name"])
            state["pending_tool_call"] = None
            self.store.save_checkpoint(
                run_id, state, "cancelled", "run_cancelled",
                {"reason": "tool_approval_rejected"},
            )
            return self.get_run(run_id)

        self.approval.record(run_id, pending["invocation_id"], grant, pending["name"])
        return await self.advance(run_id)

    # 如果程序只记得开始写，却不清楚写没写成，就需要人帮忙核对。
    async def reconcile(self, run_id: str, happened: bool) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        state = record["state"]
        pending = state.get("pending_tool_call")
        if not pending:
            raise ValueError("这个 Run 当前没有待核对的工具调用")
        invocation_id = pending["invocation_id"]
        effect = self.store.get_effect(invocation_id)
        if effect is None or effect["run_id"] != run_id:
            raise KeyError(f"effect 不存在：{invocation_id}")
        if effect["status"] != "unknown":
            raise ValueError("只有状态为 unknown 的 effect 需要人工核对")

        # 人已确认写成，直接跳到第 3 步收尾，避免把同一份报告再发一次。
        if happened:
            self.store.reconcile_effect(invocation_id, True)
            state["data"]["published"] = {
                "reconciled": True,
                "happened": True,
                "invocation_id": invocation_id,
            }
            state["pending_tool_call"] = None
            state["index"] = 3
            self.store.save_checkpoint(
                run_id, state, "running", "effect_reconciled",
                {"invocation_id": invocation_id, "happened": True},
            )
            return await self.advance(run_id)

        self.store.reconcile_effect(invocation_id, False)
        state["pending_tool_call"] = None
        state["cancel_reason"] = "effect_did_not_happen"
        self.store.save_checkpoint(
            run_id, state, "cancelled", "run_cancelled",
            {"reason": "effect_did_not_happen"},
        )
        return self.get_run(run_id)

    # 从已有进度继续。上次停在哪一步，决定了这次还需不需要模型。
    async def resume(self, run_id: str) -> dict[str, Any]:
        record = self.store.get_run(run_id)
        if record is None:
            raise KeyError(f"Run 不存在：{run_id}")
        if record["status"] not in {"failed", "running", "waiting_approval", "waiting_reconciliation"}:
            raise ValueError("只有运行中、失败或待审批/待核对的 Run 可以恢复")
        if record["status"] == "waiting_approval":
            pending = record["state"].get("pending_tool_call")
            if pending and self.store.get_decision(pending["invocation_id"]) is None:
                raise ValueError("该 Run 正在等待审批，请先提交 approve 或 reject")
        return await self.advance(run_id)


# 想替换模型或存储方式时看这里。初读工作流可以先跳过。
class AgnesHost:
    """Composition root: install plugins and required seams, then build Core."""

    def __init__(self, model_factory: Callable[[], Any] = get_deepseek_model):
        self.store = RunStore()
        self.tool_registry = ToolRegistry()
        self.loop_registry = LoopRegistry()
        AgnesDemoPlugin().install(self)
        self.approval = ApprovalSeam(self.store, self.tool_registry)
        self.core = AgnesCore(
            store=self.store,
            loops=self.loop_registry,
            registry=self.tool_registry,
            model_factory=model_factory,
            approval=self.approval,
        )
