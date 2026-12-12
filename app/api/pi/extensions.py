# 给扩展提供工具注册、上下文加工、事件监听和工具前后置钩子。
"""A tiny extension registry with lifecycle and tool-call hooks."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 从 `typing` 导入 `Any`、`Protocol`。
from typing import Any, Protocol

# 从 `langchain_core.messages` 导入 `BaseMessage`。
from langchain_core.messages import BaseMessage
# 从 `langchain_core.tools` 导入 `BaseTool`、`tool`。
from langchain_core.tools import BaseTool, tool


# 声明 `PiExtension`，约定实现者需要提供的接口。
class PiExtension(Protocol):
    # 声明名称的类型。
    name: str

    # 定义函数 `register_tools`。
    def register_tools(self) -> list[BaseTool]: ...
    # 定义异步函数 `augment_context`，在模型调用前加工本轮消息。
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]: ...
    # 定义异步函数 `on_event`。
    async def on_event(self, event: dict[str, Any]) -> None: ...
    # 定义异步函数 `before_tool_call`。
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None: ...
    # 定义异步函数 `after_tool_call`。
    async def after_tool_call(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数名称及其预期类型。
        name: str,
        # 声明参数工具参数及其预期类型。
        args: dict[str, Any],
        # 声明参数结果及其预期类型。
        result: str,
        # 声明参数`is_error`及其预期类型。
        is_error: bool,
    # `...`。
    ) -> str: ...


# 声明 `ExtensionRegistry`，把相关状态和操作放在一起。
class ExtensionRegistry:
    # 文档字符串，说明当前类或函数的职责。
    """Extensions are composed by the host and called at runtime hook points."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, extensions: list[PiExtension] | None = None):
        # 将`extensions or []`保存到 `self.extensions`。
        self.extensions = extensions or []

    # 定义函数 `register`，将定义登记到注册表。
    def register(self, extension: PiExtension) -> None:
        # 把元素追加到列表或事件日志。
        self.extensions.append(extension)

    # 定义函数 `build_tools`。
    def build_tools(self, builtins: list[BaseTool]) -> list[BaseTool]:
        # 将构造列表保存到 `tools`。
        tools = list(builtins)
        # 将遍历来源并按表达式提取所需数据保存到 `names`。
        names = {tool.name for tool in tools}
        # 遍历 `self.extensions`，当前元素赋给 `extension`。
        for extension in self.extensions:
            # 遍历 `extension.register_tools()`，当前元素赋给 `registered_tool`。
            for registered_tool in extension.register_tools():
                # 只有满足 `registered_tool.name in names` 才进入此分支。
                if registered_tool.name in names:
                    # 报告参数、保存的状态或配置不符合预期。
                    raise ValueError(f"Extension {extension.name} 注册了重复工具：{registered_tool.name}")
                # 调用 `add`。
                names.add(registered_tool.name)
                # 把元素追加到列表或事件日志。
                tools.append(registered_tool)
        # 向调用方返回工具列表。
        return tools

    # 定义异步函数 `augment_context`，在模型调用前加工本轮消息。
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        # 遍历 `self.extensions`，当前元素赋给 `extension`。
        for extension in self.extensions:
            # 将等待异步结果：调用 `augment_context`保存到 `messages`。
            messages = await extension.augment_context(messages)
        # 向调用方返回消息列表。
        return messages

    # 定义异步函数 `emit`，把事件交给已注册的监听器。
    async def emit(self, event: dict[str, Any]) -> None:
        # 遍历 `self.extensions`，当前元素赋给 `extension`。
        for extension in self.extensions:
            # 等待异步结果：调用 `on_event`。
            await extension.on_event(event)

    # 定义异步函数 `before_tool_call`。
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None:
        # 遍历 `self.extensions`，当前元素赋给 `extension`。
        for extension in self.extensions:
            # 将等待异步结果：调用 `before_tool_call`保存到 `reason`。
            reason = await extension.before_tool_call(name, args)
            # 只有满足 `reason` 才进入此分支。
            if reason:
                # 向调用方返回原因。
                return reason
        # 向调用方返回空值 `None`。
        return None

    # 定义异步函数 `after_tool_call`。
    async def after_tool_call(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数名称及其预期类型。
        name: str,
        # 声明参数工具参数及其预期类型。
        args: dict[str, Any],
        # 声明参数结果及其预期类型。
        result: str,
        # 声明参数`is_error`及其预期类型。
        is_error: bool,
    # `str`。
    ) -> str:
        # 遍历 `self.extensions`，当前元素赋给 `extension`。
        for extension in self.extensions:
            # 将等待异步结果：调用 `after_tool_call`保存到 `result`。
            result = await extension.after_tool_call(name, args, result, is_error)
        # 向调用方返回结果。
        return result


# 声明 `DemoAuditExtension`，把相关状态和操作放在一起。
class DemoAuditExtension:
    # 文档字符串，说明当前类或函数的职责。
    """Shows tool registration, transient context, and metadata-only auditing."""

    # 将文本 `demo-audit`保存到 `name`。
    name = "demo-audit"

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self):
        # 声明`self.events`的类型，初始值由构造列表给出。
        self.events: list[str] = []
        # 声明`self.tool_calls`的类型，初始值由构造列表给出。
        self.tool_calls: list[dict[str, Any]] = []

    # 定义函数 `register_tools`。
    def register_tools(self) -> list[BaseTool]:
        # 将普通函数注册为可由模型调用的工具。
        @tool
        # 定义函数 `inspect_pi_extension`。
        def inspect_pi_extension() -> str:
            # 文档字符串，说明当前类或函数的职责。
            """查询 Pi Demo 当前扩展的名称和能力。"""
            # 向调用方返回文本 `demo-audit 提供工具注册、请求上下文提示、生命周期与工具调用审计。`。
            return "demo-audit 提供工具注册、请求上下文提示、生命周期与工具调用审计。"

        # 向调用方返回构造列表。
        return [inspect_pi_extension]

    # 定义异步函数 `augment_context`，在模型调用前加工本轮消息。
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        # 将消息列表保存到 `(system, *history)`。
        system, *history = messages
        # 将调用 `model_copy`保存到 `system`。
        system = system.model_copy(update={
            # 在当前字典中设置正文：将变量插入模板生成文本。
            "content": f"{system.content}\n\n"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "当前启用了 demo-audit 扩展。用户询问扩展能力时，使用 inspect_pi_extension 查询。",
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
        # 向调用方返回构造列表。
        return [system, *history]

    # 定义异步函数 `on_event`。
    async def on_event(self, event: dict[str, Any]) -> None:
        # 把元素追加到列表或事件日志。
        self.events.append(str(event.get("type", "unknown")))

    # 定义异步函数 `before_tool_call`。
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None:
        # 只有满足 `name == 'write'` 才进入此分支。
        if name == "write":
            # 将转换为字符串保存到 `path`。
            path = str(args.get("path", ""))
            # 只有满足 `not path.startswith('workspace/')` 才进入此分支。
            if not path.startswith("workspace/"):
                # 向调用方返回文本 `写入路径不在 Demo workspace 中`。
                return "写入路径不在 Demo workspace 中"
            # 只有满足 `any((part in path.split('/') for part in ('.env', '.git', 'node_modules')))` 才进入此分支。
            if any(part in path.split("/") for part in (".env", ".git", "node_modules")):
                # 向调用方返回文本 `目标路径属于受保护目录`。
                return "目标路径属于受保护目录"
        # 向调用方返回空值 `None`。
        return None

    # 定义异步函数 `after_tool_call`。
    async def after_tool_call(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数名称及其预期类型。
        name: str,
        # 声明参数工具参数及其预期类型。
        args: dict[str, Any],
        # 声明参数结果及其预期类型。
        result: str,
        # 声明参数`is_error`及其预期类型。
        is_error: bool,
    # `str`。
    ) -> str:
        # 把元素追加到列表或事件日志。
        self.tool_calls.append({
            # 在当前字典中设置名称：名称。
            "name": name,
            # 在当前字典中设置`is_error`：`is_error`。
            "is_error": is_error,
            # 在当前字典中设置`result_length`：计算元素或字符数量。
            "result_length": len(result),
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
        # 向调用方返回结果。
        return result
