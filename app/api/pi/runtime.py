"""Pi-inspired Agent Loop: model request -> tool execution -> next turn."""
from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from langchain_core.tools import BaseTool

from .extensions import ExtensionRegistry
from .session import SessionStore


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
    return str(content)


@dataclass
class AgentState:
    """Small state snapshot similar to pi-agent-core's AgentState."""

    is_running: bool = False
    turn: int = 0
    pending_tool_calls: set[str] = field(default_factory=set)


class PiAgentRuntime:
    """Stateful loop wrapper; the SessionStore remains the canonical transcript."""

    def __init__(
        self,
        model: Any,
        session: SessionStore,
        tools: list[BaseTool],
        system_prompt: str,
        extensions: ExtensionRegistry,
        max_turns: int = 6,
    ):
        self.model = model
        self.session = session
        self.tools = extensions.build_tools(tools)
        self.tools_by_name = {tool.name: tool for tool in self.tools}
        self.bound_model = model.bind_tools(self.tools)
        self.system_prompt = system_prompt
        self.extensions = extensions
        self.max_turns = max_turns
        self.state = AgentState()
        self.events: list[dict[str, Any]] = []
        self.tool_calls: list[dict[str, Any]] = []

    async def _emit(self, event_type: str, **payload: Any) -> None:
        event = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        self.events.append(event)
        await self.extensions.emit(event)

    async def _stream_assistant(self, messages: list[Any]) -> AIMessage:
        """Collect provider chunks while exposing text deltas as lifecycle events."""
        await self._emit("message_start", role="assistant")
        aggregate: Any = None

        async for chunk in self.bound_model.astream(messages):
            aggregate = chunk if aggregate is None else aggregate + chunk
            delta = _content_text(getattr(chunk, "content", ""))
            if delta:
                await self._emit("message_update", delta=delta)

        if aggregate is None:
            raise RuntimeError("模型没有返回任何内容")

        if isinstance(aggregate, AIMessageChunk):
            message = aggregate.to_message()
        elif isinstance(aggregate, AIMessage):
            message = aggregate
        else:
            message = AIMessage(
                content=_content_text(getattr(aggregate, "content", "")),
                tool_calls=getattr(aggregate, "tool_calls", []),
            )

        if not isinstance(message, AIMessage):
            message = AIMessage(
                content=_content_text(getattr(message, "content", "")),
                tool_calls=getattr(message, "tool_calls", []),
            )

        await self._emit(
            "message_end",
            role="assistant",
            tool_call_count=len(getattr(message, "tool_calls", []) or []),
        )
        return message

    async def _execute_tool(self, call: dict[str, Any]) -> ToolMessage:
        call_id = str(call.get("id") or uuid.uuid4().hex)
        name = str(call.get("name") or "")
        raw_args = call.get("args")
        args = raw_args if isinstance(raw_args, dict) else {}

        self.state.pending_tool_calls.add(call_id)
        await self._emit(
            "tool_execution_start",
            tool_call_id=call_id,
            tool_name=name,
            args=args,
        )

        reason = await self.extensions.before_tool_call(name, args)
        is_error = False
        if reason:
            result = f"Blocked by extension: {reason}"
            is_error = True
        else:
            tool = self.tools_by_name.get(name)
            if tool is None:
                result = f"Unknown tool: {name}"
                is_error = True
            else:
                try:
                    raw_result = await tool.ainvoke(args)
                    result = _content_text(raw_result)
                except Exception as exc:  # tool errors become tool results, not loop crashes
                    result = f"Tool error ({type(exc).__name__}): {exc}"
                    is_error = True

        result = await self.extensions.after_tool_call(name, args, result, is_error)
        self.state.pending_tool_calls.discard(call_id)
        self.tool_calls.append({
            "tool_call_id": call_id,
            "name": name,
            "args": args,
            "is_error": is_error,
            "result_preview": result[:300],
        })
        await self._emit(
            "tool_execution_end",
            tool_call_id=call_id,
            tool_name=name,
            is_error=is_error,
            result_preview=result[:300],
        )
        return ToolMessage(content=result, tool_call_id=call_id, name=name or None)

    async def run(self, query: str) -> dict[str, Any]:
        if self.state.is_running:
            raise RuntimeError("Agent 正在运行，请等待当前任务结束")
        self.state.is_running = True
        final_reply = ""

        try:
            await self._emit("agent_start")
            user_message = HumanMessage(content=query)
            self.session.append_message(user_message)
            await self._emit("message_start", role="user")
            await self._emit("message_end", role="user")

            for turn in range(1, self.max_turns + 1):
                self.state.turn = turn
                await self._emit("turn_start", turn=turn)

                # Rebuild from the active session branch before every model request.
                context_messages = self.session.build_context_messages()
                request_messages: list[BaseMessage] = [
                    SystemMessage(content=self.system_prompt),
                    *context_messages,
                ]
                request_messages = await self.extensions.augment_context(request_messages)
                assistant_message = await self._stream_assistant(request_messages)
                self.session.append_message(assistant_message)

                calls = getattr(assistant_message, "tool_calls", None) or []
                if not calls:
                    final_reply = _content_text(assistant_message.content)
                    await self._emit("turn_end", turn=turn, tool_result_count=0)
                    break

                # Pi defaults to parallel tool execution. gather() returns results
                # in source order even though tool_execution_end events occur on completion.
                tool_results = await asyncio.gather(
                    *(self._execute_tool(call) for call in calls)
                )
                for tool_result in tool_results:
                    self.session.append_message(tool_result)

                await self._emit(
                    "turn_end",
                    turn=turn,
                    tool_result_count=len(tool_results),
                )
            else:
                final_reply = (
                    f"达到最大执行轮数 {self.max_turns}，请检查工具结果后继续提问。"
                )

            await self._emit("agent_end", turn=self.state.turn)
            return {
                "reply": final_reply,
                "events": self.events,
                "tool_calls": self.tool_calls,
                "session": self.session.describe(),
            }
        except Exception as exc:
            await self._emit(
                "agent_error",
                error_type=type(exc).__name__,
                message=str(exc),
            )
            raise
        finally:
            self.state.is_running = False
