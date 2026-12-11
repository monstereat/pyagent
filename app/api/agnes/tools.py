"""Tool registry and Core-owned tool runtime for the Agnes learning demo."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Literal

from .store import PROJECT_ROOT, REPORT_ROOT, RunStore

ToolEffect = Literal["read", "write"]
ToolHandler = Callable[[str, dict[str, Any]], dict[str, Any]]


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    effect: ToolEffect
    requires_approval: bool
    handler: ToolHandler


class ToolRegistry:
    """Host-assembled allow-list. The model or Loop cannot invent executable tools."""

    def __init__(self):
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"工具重复注册：{spec.name}")
        self._tools[spec.name] = spec

    def resolve(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def catalog(self) -> list[dict[str, str]]:
        return [
            {"name": tool.name, "description": tool.description, "effect": tool.effect}
            for tool in self._tools.values()
        ]


class ToolRuntime:
    """The only dispatch path: allow-list -> policy -> approval -> execute -> persist result."""

    def __init__(self, registry: ToolRegistry, store: RunStore):
        self.registry = registry
        self.store = store

    def execute(
        self,
        run_id: str,
        invocation_id: str,
        name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        cached = self.store.get_effect(invocation_id)
        if cached:
            if cached["run_id"] != run_id or cached["tool_name"] != name:
                raise ValueError("invocation_id 与原始工具调用不匹配")
            return {"status": "completed", "result": cached["result"], "cached": True}

        spec = self.registry.resolve(name)
        if spec is None:
            self.store.record_event(run_id, "tool_denied", {
                "invocation_id": invocation_id,
                "tool": name,
                "reason": "tool_not_registered",
            })
            return {"status": "denied", "reason": "tool_not_registered"}

        if spec.effect == "write" and spec.requires_approval:
            verdict = self.store.get_decision(invocation_id)
            if verdict is None:
                self.store.record_event(run_id, "tool_approval_required", {
                    "invocation_id": invocation_id,
                    "tool": name,
                    "effect": spec.effect,
                })
                return {"status": "approval_required", "invocation_id": invocation_id}
            if verdict != "approved":
                return {"status": "rejected", "invocation_id": invocation_id}

        self.store.record_event(run_id, "tool_started", {
            "invocation_id": invocation_id,
            "tool": name,
            "effect": spec.effect,
        })
        try:
            result = spec.handler(run_id, args)
            saved = self.store.save_effect(run_id, invocation_id, name, result)
        except Exception as exc:
            self.store.record_event(run_id, "tool_failed", {
                "invocation_id": invocation_id,
                "tool": name,
                "error": f"{type(exc).__name__}: {exc}",
            })
            raise

        self.store.record_event(run_id, "tool_completed", {
            "invocation_id": invocation_id,
            "tool": name,
            "cached": False,
        })
        return {"status": "completed", "result": saved["result"], "cached": False}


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


def publish_report(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    """Write only to this demo's generated reports directory."""
    content = args.get("content")
    if not isinstance(content, str) or not content.strip():
        raise ValueError("报告内容不能为空")
    if len(content) > 20000:
        raise ValueError("报告超过 20000 字符限制")
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("非法 run_id")

    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    target = REPORT_ROOT / f"{run_id}.md"
    temporary = target.with_suffix(".md.tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.replace(target)
    return {
        "saved": True,
        "path": str(target.relative_to(PROJECT_ROOT)),
        "characters": len(content),
    }


def register_demo_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="lookup_business_context",
        description="读取本地模拟销售数据，只读工具。",
        effect="read",
        requires_approval=False,
        handler=lookup_business_context,
    ))
    registry.register(ToolSpec(
        name="publish_report",
        description="将分析报告写入 Demo 输出目录；写操作必须经过人工审批。",
        effect="write",
        requires_approval=True,
        handler=publish_report,
    ))
