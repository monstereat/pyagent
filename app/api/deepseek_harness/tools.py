"""跟着 write_report 看一遍 ToolRuntime.execute。先问能不能做，最后才轮到真正写文件的函数。"""
from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from inspect import isawaitable
from typing import Any

from .events import EventBus

APPROVED_ONCE = "allowed-once"
APPROVED_SESSION = "allowed-session"
APPROVED_PERMANENT = "allowed-permanent"
REJECTED = "rejected"
UNAVAILABLE = "unavailable"


@dataclass
# 每个工具要说明模型怎么用它、它会改动什么，以及实际由谁来执行。
class ToolDefinition:
    name: str
    description: str
    effect: str
    handler: Callable[[dict[str, Any]], Any]
    parameters: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    render: Callable[[dict[str, Any], Any], str] | None = None
    concurrency_safe: Callable[[dict[str, Any]], bool] | None = None

    # 同一份销售数据，程序拿到数字，模型读到“本周销售额 9.2 万元”这样的说明。
    def renderContent(self, args: dict[str, Any], value: Any) -> str:
        if self.render is not None:
            return self.render(args, value)
        if isinstance(value, str):
            return value
        return json.dumps(value, ensure_ascii=False, default=str)


# 许可按调用编号保管。即使工具重名，也不能拿另一份报告的批准记录来用。
class ApprovalService:
    """Replaceable approval seam. Grants are bound to a call id and consumed
    once (allowed-once); session/permanent grants are not consumed."""

    def __init__(self) -> None:
        self._grants: dict[str, str] = {}

    # 用户点同意时登记许可，工具稍后再来查。
    def grant(self, call_id: str, level: str = APPROVED_ONCE) -> None:
        self._grants[call_id] = level

    # 一次性许可查过就用掉。其他级别仍保存在原调用编号下。
    def ask(self, call_id: str) -> str:
        level = self._grants.get(call_id)
        if level is None:
            return UNAVAILABLE
        if level == APPROVED_ONCE:
            del self._grants[call_id]
        return level

    # 取消许可后，同一个编号也需要重新申请。
    def revoke(self, call_id: str) -> None:
        self._grants.pop(call_id, None)


# 上层已经做完检查，这里只负责运行工具函数。
class ToolExecutor:
    """Execution seam: native/local by default, swappable for a sandbox or PTC."""

    def __init__(self, name: str = "local"):
        self.name = name

    # 普通函数直接给结果，异步函数还要等它做完。
    async def execute(self, definition: ToolDefinition, args: dict[str, Any]) -> Any:
        value = definition.handler(args)
        return await value if isawaitable(value) else value


# 同名工具可以只为某个会话提供不同的实现。
class ToolRegistry:
    """Scoped allow-list with restrictions."""

    def __init__(self) -> None:
        self._global: dict[str, ToolDefinition] = {}
        self._scoped: dict[str, dict[str, ToolDefinition]] = {}
        self._restrictions: dict[str, dict[str, set[str]]] = {}

    # 同一范围内不能重名，否则调用时无法区分。
    def register(self, definition: ToolDefinition, scope: str | None = None) -> None:
        target = self._scoped.setdefault(scope, {}) if scope else self._global
        if definition.name in target:
            raise ValueError(f"工具名称重复：{definition.name}")
        target[definition.name] = definition

    # 先找这段会话专用的工具，找不到再查公共工具。
    def get(self, name: str, scope: str | None = None) -> ToolDefinition | None:
        if scope and name in self._scoped.get(scope, {}):
            return self._scoped[scope][name]
        return self._global.get(name)

    # 有些会话只需要查资料，可以缩小发给模型的工具清单。
    def restrict(
        self,
        scope: str,
        allow: list[str] | None = None,
        deny: list[str] | None = None,
    ) -> None:
        self._restrictions[scope] = {
            "allow": set(allow or []),
            "deny": set(deny or []),
        }

    # 如果同一工具同时出现在允许和禁止清单里，禁止优先。
    def allowed(self, name: str, scope: str | None) -> bool:
        if scope is None:
            return True
        rule = self._restrictions.get(scope)
        if rule is None:
            return True
        if name in rule["deny"]:
            return False
        if rule["allow"] and name not in rule["allow"]:
            return False
        return True

    # 清单和实际执行都用 allowed 判断，避免模型猜出工具名后绕过限制。
    def schemas(self, scope: str | None = None) -> list[dict[str, Any]]:
        visible = []
        for definition in self._global.values():
            if self.allowed(definition.name, scope):
                visible.append(definition)
        if scope:
            for definition in self._scoped.get(scope, {}).values():
                if self.allowed(definition.name, scope):
                    visible.append(definition)
        return [
            {
                "name": d.name,
                "description": d.description,
                "parameters": d.parameters,
            }
            for d in visible
        ]


# 把一次工具请求变成执行结果，或者告诉主循环还缺谁的同意。
class ToolRuntime:
    """All tool side effects pass through this one execution boundary."""

    def __init__(
        self,
        registry: ToolRegistry,
        events: EventBus,
        approval: ApprovalService | None = None,
        executor: ToolExecutor | None = None,
    ) -> None:
        self.registry = registry
        self.events = events
        self.approval = approval
        self.executor = executor or ToolExecutor()
        self.guards: list[Callable[[dict[str, Any]], str | None]] = []

    # 例如检查写入目录，这种限制即使人点了同意也要执行。
    def guard(self, guard: Callable[[dict[str, Any]], str | None]) -> None:
        """Register a monotonic guard: it can only reject, never allow."""
        self.guards.append(guard)

    # 从这里开始追一次写报告请求。先找到工具，再请插件判断能不能执行。
    async def execute(
        self,
        call: dict[str, Any],
        scope: str | None = None,
        signal: Any = None,
    ) -> dict[str, Any]:
        # 比如销售助手知道查库存的工具名，也得先检查它有没有查库存的权限。
        if not self.registry.allowed(call["name"], scope):
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "status": "denied",
                "is_error": True,
                "content": "当前助手无权使用这个工具",
            }

        definition = self.registry.get(call["name"], scope)
        if definition is None:
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": "工具未注册或不在当前作用域内",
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
        # 审批插件在这一步检查当前调用编号有没有许可。
        decision = await self.events.waterfall(
            "tools/pre-execute", decision, terminal=lambda value: value
        )

        for guard in tuple(self.guards):
            reason = guard(decision)
            if reason:
                return {
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "content": reason,
                    "status": "denied",
                    "is_error": True,
                }

        # 没获准就把等待原因交回主循环，此时还没运行写入函数。
        if decision["needs_approval"]:
            verdict = self.approval.ask(call["id"]) if self.approval else UNAVAILABLE
            if verdict not in {APPROVED_ONCE, APPROVED_SESSION, APPROVED_PERMANENT}:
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

        # 到这里才会实际读数据或写文件。结果分两份，value 给程序用，content 给模型读。
        async def dispatchToolBody(payload: dict[str, Any]) -> dict[str, Any]:
            active_call = payload["call"]
            active_definition = payload["definition"]
            # 插件能调整输入参数，但不能把已经批准的工具偷换成另一个工具。
            if active_definition is not definition or active_call["name"] != definition.name:
                return {"tool_call_id": call["id"], "name": active_call["name"], "status": "denied",
                        "is_error": True, "content": "更换工具后需要重新检查权限"}
            if signal is not None and getattr(signal, "cancelled", False):
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "content": "aborted before dispatch",
                    "status": "aborted",
                    "is_error": True,
                }
            try:
                value = await self.executor.execute(
                    active_definition, active_call.get("args", {})
                )
                content = active_definition.renderContent(
                    active_call.get("args", {}), value
                )
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "value": value,
                    "content": content,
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

        # 插件可以在工具执行前改变请求，也能在执行后处理回执。
        outcome = await self.events.waterfall(
            "tools/execute", {"call": call, "definition": definition},
            terminal=dispatchToolBody,
        )
        outcome = await self.events.waterfall(
            "tools/post-execute", outcome, terminal=lambda value: value
        )
        self.events.emit("tools/result", outcome)
        return outcome

    # 只有工具明确说明可以一起执行时，调用者才有依据并发安排。
    def isConcurrencySafe(self, definition: ToolDefinition, args: dict[str, Any]) -> bool:
        if definition.concurrency_safe is None:
            return False
        return definition.concurrency_safe(args) is True
