"""Tool registry and the shared, policy-aware execution pipeline."""

from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import isawaitable
from typing import Any

from .events import EventBus


@dataclass
class ToolDefinition:
    name: str
    description: str
    effect: str
    handler: Callable[[dict[str, Any]], Any]
    parameters: dict[str, Any] = field(default_factory=dict)


class ToolRegistry:
    def __init__(self) -> None:
        self._definitions: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"工具名称重复：{definition.name}")
        self._definitions[definition.name] = definition

    def get(self, name: str) -> ToolDefinition | None:
        return self._definitions.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": item.name,
                "description": item.description,
                "parameters": item.parameters,
            }
            for item in self._definitions.values()
        ]


class OneShotApproval:
    """Approval is bound to one exact tool-call id and consumed once."""

    def __init__(self) -> None:
        self._approved_call_ids: set[str] = set()

    def grant(self, call_id: str) -> None:
        self._approved_call_ids.add(call_id)

    def consume(self, call_id: str) -> bool:
        if call_id not in self._approved_call_ids:
            return False
        self._approved_call_ids.remove(call_id)
        return True


class ToolRuntime:
    """All tool side effects pass through this one execution boundary."""

    def __init__(self, registry: ToolRegistry, events: EventBus) -> None:
        self.registry = registry
        self.events = events

    async def execute(self, call: dict[str, Any]) -> dict[str, Any]:
        definition = self.registry.get(call["name"])
        if definition is None:
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": "工具未注册",
                "status": "failed",
                "is_error": True,
            }

        decision = {
            "call": call,
            "definition": definition,
            "allowed": True,
            "needs_approval": False,
            "reason": None,
        }
        decision = await self.events.waterfall(
            "tools/pre-execute",
            decision,
            terminal=lambda value: value,
        )

        if decision["needs_approval"]:
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": decision["reason"] or "需要人工审批",
                "status": "approval_required",
                "is_error": False,
            }
        if not decision["allowed"]:
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": decision["reason"] or "工具调用被策略拒绝",
                "status": "denied",
                "is_error": True,
            }

        async def execute_body(payload: dict[str, Any]) -> dict[str, Any]:
            active_call = payload["call"]
            active_definition = payload["definition"]
            try:
                value = active_definition.handler(active_call.get("args", {}))
                if isawaitable(value):
                    value = await value
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "content": str(value),
                    "status": "completed",
                    "is_error": False,
                }
            except Exception as exc:
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "content": f"{type(exc).__name__}: {exc}",
                    "status": "failed",
                    "is_error": True,
                }

        outcome = await self.events.waterfall(
            "tools/execute",
            {"call": call, "definition": definition},
            terminal=execute_body,
        )
        outcome = await self.events.waterfall(
            "tools/post-execute",
            outcome,
            terminal=lambda value: value,
        )
        self.events.emit("tools/result", outcome)
        return outcome
