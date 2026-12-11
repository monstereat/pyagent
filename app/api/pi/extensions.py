"""A tiny extension registry with lifecycle and tool-call hooks."""
from __future__ import annotations

from typing import Any, Protocol


class PiExtension(Protocol):
    name: str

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
    """Collects lifecycle events and tool-call metadata without storing tool contents."""

    name = "demo-audit"

    def __init__(self):
        self.events: list[str] = []
        self.tool_calls: list[dict[str, Any]] = []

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
