"""A tiny extension registry with lifecycle and tool-call hooks."""
from __future__ import annotations

from typing import Any, Protocol

from langchain_core.messages import BaseMessage
from langchain_core.tools import BaseTool, tool


class PiExtension(Protocol):
    name: str

    def register_tools(self) -> list[BaseTool]: ...
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]: ...
    async def on_event(self, event: dict[str, Any]) -> None: ...
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None: ...
    async def after_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        result: str,
        is_error: bool,
    ) -> str: ...


class ExtensionRegistry:
    """Extensions are composed by the host and called at runtime hook points."""

    def __init__(self, extensions: list[PiExtension] | None = None):
        self.extensions = extensions or []

    def register(self, extension: PiExtension) -> None:
        self.extensions.append(extension)

    def build_tools(self, builtins: list[BaseTool]) -> list[BaseTool]:
        tools = list(builtins)
        names = {tool.name for tool in tools}
        for extension in self.extensions:
            for registered_tool in extension.register_tools():
                if registered_tool.name in names:
                    raise ValueError(f"Extension {extension.name} 注册了重复工具：{registered_tool.name}")
                names.add(registered_tool.name)
                tools.append(registered_tool)
        return tools

    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        for extension in self.extensions:
            messages = await extension.augment_context(messages)
        return messages

    async def emit(self, event: dict[str, Any]) -> None:
        for extension in self.extensions:
            await extension.on_event(event)

    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None:
        for extension in self.extensions:
            reason = await extension.before_tool_call(name, args)
            if reason:
                return reason
        return None

    async def after_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        result: str,
        is_error: bool,
    ) -> str:
        for extension in self.extensions:
            result = await extension.after_tool_call(name, args, result, is_error)
        return result


class DemoAuditExtension:
    """Shows tool registration, transient context, and metadata-only auditing."""

    name = "demo-audit"

    def __init__(self):
        self.events: list[str] = []
        self.tool_calls: list[dict[str, Any]] = []

    def register_tools(self) -> list[BaseTool]:
        @tool
        def inspect_pi_extension() -> str:
            """查询 Pi Demo 当前扩展的名称和能力。"""
            return "demo-audit 提供工具注册、请求上下文提示、生命周期与工具调用审计。"

        return [inspect_pi_extension]

    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        system, *history = messages
        system = system.model_copy(update={
            "content": f"{system.content}\n\n"
            "当前启用了 demo-audit 扩展。用户询问扩展能力时，使用 inspect_pi_extension 查询。",
        })
        return [system, *history]

    async def on_event(self, event: dict[str, Any]) -> None:
        self.events.append(str(event.get("type", "unknown")))

    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None:
        if name == "write":
            path = str(args.get("path", ""))
            if not path.startswith("workspace/"):
                return "写入路径不在 Demo workspace 中"
            if any(part in path.split("/") for part in (".env", ".git", "node_modules")):
                return "目标路径属于受保护目录"
        return None

    async def after_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        result: str,
        is_error: bool,
    ) -> str:
        self.tool_calls.append({
            "name": name,
            "is_error": is_error,
            "result_length": len(result),
        })
        return result
