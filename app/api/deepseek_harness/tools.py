# 把工具定义转为模型可见的 schema，并执行审批、调用和结果包装。
"""Tool registry and the shared, policy-aware execution pipeline."""

# 从 `collections.abc` 导入 `Callable`。
from collections.abc import Callable
# 从 `dataclasses` 导入 `dataclass`、`field`。
from dataclasses import dataclass, field
# 从 `inspect` 导入 `isawaitable`。
from inspect import isawaitable
# 从 `typing` 导入 `Any`。
from typing import Any

# 从 `.events` 导入 `EventBus`。
from .events import EventBus


# 根据字段声明生成构造方法等基础方法。
@dataclass
# 声明 `ToolDefinition`，把相关状态和操作放在一起。
class ToolDefinition:
    # 声明名称的类型。
    name: str
    # 声明供文档或模型阅读的说明的类型。
    description: str
    # 声明已记录的工具副作用的类型。
    effect: str
    # 声明事件处理器的类型。
    handler: Callable[[dict[str, Any]], Any]
    # 声明`parameters`的类型，初始值由调用 `field`给出。
    parameters: dict[str, Any] = field(default_factory=dict)


# 声明 `ToolRegistry`，把相关状态和操作放在一起。
class ToolRegistry:
    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self) -> None:
        # 声明`self._definitions`的类型，初始值由按下列键值组装字典给出。
        self._definitions: dict[str, ToolDefinition] = {}

    # 定义函数 `register`，将定义登记到注册表。
    def register(self, definition: ToolDefinition) -> None:
        # 只有满足 `definition.name in self._definitions` 才进入此分支。
        if definition.name in self._definitions:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError(f"工具名称重复：{definition.name}")
        # 将`definition`保存到 `self._definitions[definition.name]`。
        self._definitions[definition.name] = definition

    # 定义函数 `get`，按键读取字典值，缺少该键时使用默认值。
    def get(self, name: str) -> ToolDefinition | None:
        # 向调用方返回按键读取字典值，缺少该键时使用默认值。
        return self._definitions.get(name)

    # 定义函数 `schemas`。
    def schemas(self) -> list[dict[str, Any]]:
        # 向调用方返回遍历来源并按表达式提取所需数据。
        return [
            # 按下列键值组装字典。
            {
                # 在当前字典中设置名称：当前元素的名称。
                "name": item.name,
                # 在当前字典中设置供文档或模型阅读的说明：当前元素的供文档或模型阅读的说明。
                "description": item.description,
                # 在当前字典中设置`parameters`：当前元素的`parameters`。
                "parameters": item.parameters,
            # 结束当前参数列表或数据容器，回到外层表达式。
            }
            # 为前面的推导表达式逐项提供输入。
            for item in self._definitions.values()
        # 结束当前参数列表或数据容器，回到外层表达式。
        ]


# 声明 `OneShotApproval`，把相关状态和操作放在一起。
class OneShotApproval:
    # 文档字符串，说明当前类或函数的职责。
    """Approval is bound to one exact tool-call id and consumed once."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self) -> None:
        # 声明`self._approved_call_ids`的类型，初始值由构造用于去重或成员判断的集合给出。
        self._approved_call_ids: set[str] = set()

    # 定义函数 `grant`。
    def grant(self, call_id: str) -> None:
        # 调用 `add`。
        self._approved_call_ids.add(call_id)

    # 定义函数 `consume`。
    def consume(self, call_id: str) -> bool:
        # 只有满足 `call_id not in self._approved_call_ids` 才进入此分支。
        if call_id not in self._approved_call_ids:
            # 向调用方返回`False`。
            return False
        # 调用 `remove`。
        self._approved_call_ids.remove(call_id)
        # 向调用方返回`True`。
        return True


# 声明 `ToolRuntime`，把相关状态和操作放在一起。
class ToolRuntime:
    # 文档字符串，说明当前类或函数的职责。
    """All tool side effects pass through this one execution boundary."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, registry: ToolRegistry, events: EventBus) -> None:
        # 将注册表保存到 `self.registry`。
        self.registry = registry
        # 将事件列表保存到 `self.events`。
        self.events = events

    # 定义异步函数 `execute`，执行指定的数据库语句或工具逻辑。
    async def execute(self, call: dict[str, Any]) -> dict[str, Any]:
        # 将按键读取字典值，缺少该键时使用默认值保存到 `definition`。
        definition = self.registry.get(call["name"])
        # 只有满足 `definition is None` 才进入此分支。
        if definition is None:
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置工具调用标识：从工具调用取标识。
                "tool_call_id": call["id"],
                # 在当前字典中设置名称：从工具调用取名称。
                "name": call["name"],
                # 在当前字典中设置正文：文本 `工具未注册`。
                "content": "工具未注册",
                # 在当前字典中设置执行状态：文本 `failed`。
                "status": "failed",
                # 在当前字典中设置`is_error`：`True`。
                "is_error": True,
            # 结束当前参数列表或数据容器，回到外层表达式。
            }

        # 将按下列键值组装字典保存到 `decision`。
        decision = {
            # 在当前字典中设置工具调用：工具调用。
            "call": call,
            # 在当前字典中设置`definition`：`definition`。
            "definition": definition,
            # 在当前字典中设置`allowed`：`True`。
            "allowed": True,
            # 在当前字典中设置`needs_approval`：`False`。
            "needs_approval": False,
            # 在当前字典中设置原因：空值 `None`。
            "reason": None,
        # 结束当前参数列表或数据容器，回到外层表达式。
        }
        # 将等待异步结果：调用 `waterfall`保存到 `decision`。
        decision = await self.events.waterfall(
            # 文本 `tools/pre-execute`。
            "tools/pre-execute",
            # `decision`。
            decision,
            # 传入`terminal`：`lambda value: value`。
            terminal=lambda value: value,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )

        # 只有满足 `decision['needs_approval']` 才进入此分支。
        if decision["needs_approval"]:
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置工具调用标识：从工具调用取标识。
                "tool_call_id": call["id"],
                # 在当前字典中设置名称：从工具调用取名称。
                "name": call["name"],
                # 在当前字典中设置正文：`decision['reason'] or '需要人工审批'`。
                "content": decision["reason"] or "需要人工审批",
                # 在当前字典中设置执行状态：文本 `approval_required`。
                "status": "approval_required",
                # 在当前字典中设置`is_error`：`False`。
                "is_error": False,
            # 结束当前参数列表或数据容器，回到外层表达式。
            }
        # 只有满足 `not decision['allowed']` 才进入此分支。
        if not decision["allowed"]:
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置工具调用标识：从工具调用取标识。
                "tool_call_id": call["id"],
                # 在当前字典中设置名称：从工具调用取名称。
                "name": call["name"],
                # 在当前字典中设置正文：`decision['reason'] or '工具调用被策略拒绝'`。
                "content": decision["reason"] or "工具调用被策略拒绝",
                # 在当前字典中设置执行状态：文本 `denied`。
                "status": "denied",
                # 在当前字典中设置`is_error`：`True`。
                "is_error": True,
            # 结束当前参数列表或数据容器，回到外层表达式。
            }

        # 定义异步函数 `execute_body`。
        async def execute_body(payload: dict[str, Any]) -> dict[str, Any]:
            # 将从事件载荷取工具调用保存到 `active_call`。
            active_call = payload["call"]
            # 将从事件载荷取`definition`保存到 `active_definition`。
            active_definition = payload["definition"]
            # 尝试执行下方逻辑，发生异常时转交对应处理分支。
            try:
                # 将调用 `handler`保存到 `value`。
                value = active_definition.handler(active_call.get("args", {}))
                # 只有满足 `isawaitable(value)` 才进入此分支。
                if isawaitable(value):
                    # 将等待异步结果：值保存到 `value`。
                    value = await value
                # 向调用方返回按下列键值组装字典。
                return {
                    # 在当前字典中设置工具调用标识：从当前使用工具调用取标识。
                    "tool_call_id": active_call["id"],
                    # 在当前字典中设置名称：`active_definition`的名称。
                    "name": active_definition.name,
                    # 在当前字典中设置正文：转换为字符串。
                    "content": str(value),
                    # 在当前字典中设置执行状态：文本 `completed`。
                    "status": "completed",
                    # 在当前字典中设置`is_error`：`False`。
                    "is_error": False,
                # 结束当前参数列表或数据容器，回到外层表达式。
                }
            # 捕获 `Exception`，按此分支处理。
            except Exception as exc:
                # 向调用方返回按下列键值组装字典。
                return {
                    # 在当前字典中设置工具调用标识：从当前使用工具调用取标识。
                    "tool_call_id": active_call["id"],
                    # 在当前字典中设置名称：`active_definition`的名称。
                    "name": active_definition.name,
                    # 在当前字典中设置正文：将变量插入模板生成文本。
                    "content": f"{type(exc).__name__}: {exc}",
                    # 在当前字典中设置执行状态：文本 `failed`。
                    "status": "failed",
                    # 在当前字典中设置`is_error`：`True`。
                    "is_error": True,
                # 结束当前参数列表或数据容器，回到外层表达式。
                }

        # 将等待异步结果：调用 `waterfall`保存到 `outcome`。
        outcome = await self.events.waterfall(
            # 文本 `tools/execute`。
            "tools/execute",
            # 在当前字典中设置工具调用：工具调用。
            {"call": call, "definition": definition},
            # 传入`terminal`：`execute_body`。
            terminal=execute_body,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
        # 将等待异步结果：调用 `waterfall`保存到 `outcome`。
        outcome = await self.events.waterfall(
            # 文本 `tools/post-execute`。
            "tools/post-execute",
            # 执行结果。
            outcome,
            # 传入`terminal`：`lambda value: value`。
            terminal=lambda value: value,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
        # 把事件交给已注册的监听器。
        self.events.emit("tools/result", outcome)
        # 向调用方返回执行结果。
        return outcome
