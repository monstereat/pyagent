"""先看 dispatch 里两次检查。上次有没有做过？这次有没有获准？"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Callable, Literal

from .store import (
    GRANT_ONCE,
    GRANT_PERMANENT,
    GRANT_REJECTED,
    GRANT_SESSION,
    PROJECT_ROOT,
    REPORT_ROOT,
    RunStore,
)

ToolEffect = Literal["read", "write"]
ToolHandler = Callable[[str, dict[str, Any]], dict[str, Any]]
DenyPredicate = Callable[[dict[str, Any]], str | None]

_GRANT_RANK = {
    GRANT_REJECTED: 0,
    GRANT_ONCE: 1,
    GRANT_SESSION: 2,
    GRANT_PERMANENT: 3,
}


@dataclass(frozen=True)
# 工具除了要说明怎么调用，还要声明它会不会改文件。
class ToolSpec:
    """A tool declaration plus the policy that gates its side effects."""

    name: str
    description: str
    effect: ToolEffect
    handler: ToolHandler
    approval: str | None = None
    deny: DenyPredicate | None = None
    replay: bool = False

    # 把权限规则算成一个便于比较的值，规则变了就要重新确认。
    def digest(self) -> str:
        """Definition fingerprint; permanent/session grants bind to it so a
        changed definition invalidates prior grants."""
        return hashlib.sha256(
            f"{self.name}|{self.effect}|{self.approval}|{self.replay}".encode("utf-8")
        ).hexdigest()


# 工作流只需给出工具名，具体调用哪个函数由这里查找。
class ToolRegistry:
    """Host-assembled allow-list. The model or Loop cannot invent executable tools."""

    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    # 同名工具会让原来的审批对象变得含糊，所以不允许重复登记。
    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"工具重复注册：{spec.name}")
        self._tools[spec.name] = spec

    # 不认识的工具不能执行，交给调用方说明原因。
    def resolve(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    # 查看工具清单时只展示用途和要求，不执行函数。
    def catalog(self) -> list[dict[str, str]]:
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "effect": tool.effect,
                "approval": tool.approval or "none",
                "replay": tool.replay,
            }
            for tool in self._tools.values()
        ]


# 工作流可以提交一件事，也能提交多件。每件都要走相同的检查。
class ToolRuntime:
    """The replaceable scheduling seam: batch/parallel strategy lives here.

    It does NOT authorize, approve, or persist effects. Those belong to the
    Core-owned :class:`ToolRuntimeExecution`.
    """

    def __init__(self, execution: "ToolRuntimeExecution", max_parallel: int = 1):
        self.execution = execution
        self.max_parallel = max_parallel

    def execute(self, call: dict[str, Any]) -> dict[str, Any]:
        return self.execution.dispatch(call)

    # 这里按顺序逐个执行，前面的操作可能影响后面的决定。
    def batch(self, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [self.execution.dispatch(call) for call in calls]


# 审批、实际执行和保存结果都在这里衔接。
class ToolRuntimeExecution:
    """Core-owned dispatch: allow-list -> deny -> approval -> intent -> settle."""

    def __init__(self, registry: ToolRegistry, store: RunStore):
        self.registry = registry
        self.store = store

    # 假设刚写完报告服务就重启了。恢复时，先用原来的调用编号查上次做到了哪里。
    def dispatch(self, call: dict[str, Any]) -> dict[str, Any]:
        invocation_id = call["invocation_id"]
        run_id = call["run_id"]
        name = call["name"]
        args = call.get("args", {})

        effect = self.store.get_effect(invocation_id)
        # 已经有结果就直接用。只有开始记录却没有结果时，先请人核对。
        if effect is not None:
            if effect["run_id"] != run_id or effect["tool_name"] != name:
                raise ValueError("invocation_id 与原始工具调用不匹配")
            if effect["status"] == "settled":
                return {"status": "completed", "result": effect["result"], "cached": True}
            return {"status": "reconciliation_required", "invocation_id": invocation_id}

        spec = self.registry.resolve(name)
        if spec is None:
            self.store.record_event(run_id, "tool_denied", {
                "invocation_id": invocation_id,
                "tool": name,
                "reason": "tool_not_registered",
            })
            return {"status": "denied", "reason": "tool_not_registered"}

        # 即使有人点过同意，工具自身明令禁止的参数也不能通过。
        if spec.deny is not None:
            reason = spec.deny(args)
            if reason:
                self.store.record_event(run_id, "tool_denied", {
                    "invocation_id": invocation_id,
                    "tool": name,
                    "reason": reason,
                })
                return {"status": "denied", "reason": reason}

        # 查数据和写报告从这里分开。写报告时要找到与本次调用对应的授权。
        if spec.effect == "write" and spec.approval:
            decision = self.store.get_decision(invocation_id)
            if decision is None:
                self.store.record_event(run_id, "tool_approval_required", {
                    "invocation_id": invocation_id,
                    "tool": name,
                    "effect": spec.effect,
                })
                return {"status": "approval_required", "invocation_id": invocation_id}
            if decision["grant"] == GRANT_REJECTED:
                return {"status": "rejected", "invocation_id": invocation_id}
            if _GRANT_RANK[decision["grant"]] < _GRANT_RANK[spec.approval]:
                return {"status": "approval_required", "invocation_id": invocation_id}
            # 要继续使用之前的许可，先确认规则没有变化。一次性许可则要检查有没有用过。
            if decision["grant"] in {GRANT_SESSION, GRANT_PERMANENT}:
                if decision["policy_digest"] != spec.digest():
                    return {"status": "approval_required", "invocation_id": invocation_id}
            else:  # allowed-once
                if not self.store.consume_decision(invocation_id, invocation_id):
                    return {"status": "denied", "reason": "decision_already_consumed"}

        self.store.record_effect_intent(run_id, invocation_id, name)
        self.store.record_event(run_id, "tool_started", {
            "invocation_id": invocation_id,
            "tool": name,
            "effect": spec.effect,
        })

        # 文件可能已经写成，但保存回执时出了错。所以异常后先核实，不能立刻再写一次。
        try:
            result = spec.handler(run_id, args)
            self.store.settle_effect(invocation_id, result)
        except Exception as exc:
            self.store.mark_effect_unknown(invocation_id)
            self.store.record_event(run_id, "tool_failed", {
                "invocation_id": invocation_id,
                "tool": name,
                "error": f"{type(exc).__name__}: {exc}",
            })
            return {
                "status": "unknown",
                "invocation_id": invocation_id,
                "reason": f"{type(exc).__name__}: {exc}",
            }

        self.store.record_event(run_id, "tool_completed", {
            "invocation_id": invocation_id,
            "tool": name,
        })
        return {"status": "completed", "result": result, "cached": False}


# 用固定的店铺资料做练习，真正请求模型的是后面写草稿那一步。
def lookup_business_context(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    """Return fictional local fixture data; this is not a real commerce connector."""
    return {
        "source": "local-demo-fixture",
        "period": "本周对比上周",
        "sales": {"last_week": 100000, "this_week": 82000, "change_percent": -18},
        "traffic_change_percent": -3,
        "conversion_change_percent": -15,
        "refund_rate_change_points": 2,
        "inventory_note": "主推商品 A 曾缺货两天",
        "query": str(args.get("query", ""))[:500],
    }


# 这里的发布只是在本机保存一份报告，没有对外发送。
def publish_report(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    """Write only to this demo's generated reports directory."""
    content = args.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("报告内容不能为空")
    if len(content) > 20000:
        raise ValueError("报告超过 20000 字符限制")

    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    target = REPORT_ROOT / f"{run_id}.md"
    # 先写完临时文件再替换，减少别人看到半份报告的机会。
    temporary = target.with_suffix(".md.tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(target)
    return {
        "saved": True,
        "path": str(target.relative_to(PROJECT_ROOT)),
        "characters": len(content),
    }


# 第一次读时只看两个工具的 effect，就知道哪个需要等审批。
def register_demo_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="lookup_business_context",
        description="读取本地模拟销售数据，只读工具。",
        effect="read",
        handler=lookup_business_context,
    ))
    registry.register(ToolSpec(
        name="publish_report",
        description="将分析报告写入 Demo 输出目录；写操作必须经过人工审批。",
        effect="write",
        approval=GRANT_ONCE,
        handler=publish_report,
    ))
