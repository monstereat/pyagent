# 按模型轮次推进 Agent，流式收集模型响应，并处理工具调用。
"""Pi-inspired Agent Loop: model request -> tool execution -> next turn."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 导入 `asyncio`，供本模块调用。
import asyncio
# 导入 `uuid`，供本模块调用。
import uuid
# 从 `dataclasses` 导入 `dataclass`、`field`。
from dataclasses import dataclass, field
# 从 `datetime` 导入 `datetime`、`timezone`。
from datetime import datetime, timezone
# 从 `typing` 导入 `Any`。
from typing import Any

# 从 `langchain_core.messages` 导入 `AIMessage`、`AIMessageChunk`、`BaseMessage`、`HumanMessage`、`SystemMessage`、`ToolMessage`。
from langchain_core.messages import (
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    AIMessage,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    AIMessageChunk,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    BaseMessage,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    HumanMessage,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    SystemMessage,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    ToolMessage,
# 结束当前参数列表或数据容器，回到外层表达式。
)
# 从 `langchain_core.tools` 导入 `BaseTool`。
from langchain_core.tools import BaseTool

# 从 `.extensions` 导入 `ExtensionRegistry`。
from .extensions import ExtensionRegistry
# 从 `.session` 导入 `SessionStore`。
from .session import SessionStore


# 定义函数 `_content_text`。
def _content_text(content: Any) -> str:
    # 只有满足 `isinstance(content, str)` 才进入此分支。
    if isinstance(content, str):
        # 向调用方返回正文。
        return content
    # 只有满足 `isinstance(content, list)` 才进入此分支。
    if isinstance(content, list):
        # 向调用方返回用指定分隔符连接文本。
        return "\n".join(
            # 转换为字符串。
            str(item.get("text", ""))
            # 为前面的推导表达式逐项提供输入。
            for item in content
            # 仅保留符合此条件的元素。
            if isinstance(item, dict) and item.get("type") == "text"
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
    # 向调用方返回转换为字符串。
    return str(content)


# 根据字段声明生成构造方法等基础方法。
@dataclass
# 声明 `AgentState`，把相关状态和操作放在一起。
class AgentState:
    # 文档字符串，说明当前类或函数的职责。
    """Small state snapshot similar to pi-agent-core's AgentState."""

    # 声明`is_running`的类型，初始值由`False`给出。
    is_running: bool = False
    # 声明模型轮次的类型，初始值由`0`给出。
    turn: int = 0
    # 声明待处理项工具工具调用列表的类型，初始值由调用 `field`给出。
    pending_tool_calls: set[str] = field(default_factory=set)


# 声明 `PiAgentRuntime`，把相关状态和操作放在一起。
class PiAgentRuntime:
    # 文档字符串，说明当前类或函数的职责。
    """Stateful loop wrapper; the SessionStore remains the canonical transcript."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数模型及其预期类型。
        model: Any,
        # 声明参数会话及其预期类型。
        session: SessionStore,
        # 声明参数工具列表及其预期类型。
        tools: list[BaseTool],
        # 声明参数系统提示词及其预期类型。
        system_prompt: str,
        # 声明参数扩展列表及其预期类型。
        extensions: ExtensionRegistry,
        # 声明参数`max_turns`及其预期类型。
        max_turns: int = 6,
    # 结束当前参数列表或数据容器，回到外层表达式。
    ):
        # 将模型保存到 `self.model`。
        self.model = model
        # 将会话保存到 `self.session`。
        self.session = session
        # 将调用 `build_tools`保存到 `self.tools`。
        self.tools = extensions.build_tools(tools)
        # 将遍历来源并按表达式提取所需数据保存到 `self.tools_by_name`。
        self.tools_by_name = {tool.name: tool for tool in self.tools}
        # 将将工具签名绑定到模型请求保存到 `self.bound_model`。
        self.bound_model = model.bind_tools(self.tools)
        # 将系统提示词保存到 `self.system_prompt`。
        self.system_prompt = system_prompt
        # 将扩展列表保存到 `self.extensions`。
        self.extensions = extensions
        # 将`max_turns`保存到 `self.max_turns`。
        self.max_turns = max_turns
        # 将调用 `AgentState`保存到 `self.state`。
        self.state = AgentState()
        # 声明`self.events`的类型，初始值由构造列表给出。
        self.events: list[dict[str, Any]] = []
        # 声明`self.tool_calls`的类型，初始值由构造列表给出。
        self.tool_calls: list[dict[str, Any]] = []

    # 定义异步函数 `_emit`。
    async def _emit(self, event_type: str, **payload: Any) -> None:
        # 将按下列键值组装字典保存到 `event`。
        event = {
            # 在当前字典中设置`type`：`event_type`。
            "type": event_type,
            # 在当前字典中设置`timestamp`：转为 ISO 格式的时间字符串。
            "timestamp": datetime.now(timezone.utc).isoformat(),
            # 事件载荷。
            **payload,
        # 结束当前参数列表或数据容器，回到外层表达式。
        }
        # 把元素追加到列表或事件日志。
        self.events.append(event)
        # 等待异步结果：把事件交给已注册的监听器。
        await self.extensions.emit(event)

    # 定义异步函数 `_stream_assistant`。
    async def _stream_assistant(self, messages: list[Any]) -> AIMessage:
        # 文档字符串，说明当前类或函数的职责。
        """Collect provider chunks while exposing text deltas as lifecycle events."""
        # 等待异步结果：调用 `_emit`。
        await self._emit("message_start", role="assistant")
        # 声明`aggregate`的类型，初始值由空值 `None`给出。
        aggregate: Any = None

        # 遍历 `self.bound_model.astream(messages)`，当前元素赋给 `chunk`。
        async for chunk in self.bound_model.astream(messages):
            # 将`chunk if aggregate is None else aggregate + chunk`保存到 `aggregate`。
            aggregate = chunk if aggregate is None else aggregate + chunk
            # 将调用 `_content_text`保存到 `delta`。
            delta = _content_text(getattr(chunk, "content", ""))
            # 只有满足 `delta` 才进入此分支。
            if delta:
                # 等待异步结果：调用 `_emit`。
                await self._emit("message_update", delta=delta)

        # 只有满足 `aggregate is None` 才进入此分支。
        if aggregate is None:
            # 报告当前流程无法继续的原因。
            raise RuntimeError("模型没有返回任何内容")

        # 只有满足 `isinstance(aggregate, AIMessageChunk)` 才进入此分支。
        if isinstance(aggregate, AIMessageChunk):
            # 将调用 `to_message`保存到 `message`。
            message = aggregate.to_message()
        # 只有满足 `isinstance(aggregate, AIMessage)` 才进入此分支。
        elif isinstance(aggregate, AIMessage):
            # 将`aggregate`保存到 `message`。
            message = aggregate
        # 前面的条件不成立时执行此分支。
        else:
            # 将构造助手消息保存到 `message`。
            message = AIMessage(
                # 传入正文：调用 `_content_text`。
                content=_content_text(getattr(aggregate, "content", "")),
                # 传入工具工具调用列表：调用 `getattr`。
                tool_calls=getattr(aggregate, "tool_calls", []),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )

        # 只有满足 `not isinstance(message, AIMessage)` 才进入此分支。
        if not isinstance(message, AIMessage):
            # 将构造助手消息保存到 `message`。
            message = AIMessage(
                # 传入正文：调用 `_content_text`。
                content=_content_text(getattr(message, "content", "")),
                # 传入工具工具调用列表：调用 `getattr`。
                tool_calls=getattr(message, "tool_calls", []),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )

        # 等待异步结果：调用 `_emit`。
        await self._emit(
            # 文本 `message_end`。
            "message_end",
            # 传入消息角色：文本 `assistant`。
            role="assistant",
            # 传入工具工具调用数量：计算元素或字符数量。
            tool_call_count=len(getattr(message, "tool_calls", []) or []),
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
        # 向调用方返回消息。
        return message

    # 定义异步函数 `_execute_tool`。
    async def _execute_tool(self, call: dict[str, Any]) -> ToolMessage:
        # 将转换为字符串保存到 `call_id`。
        call_id = str(call.get("id") or uuid.uuid4().hex)
        # 将转换为字符串保存到 `name`。
        name = str(call.get("name") or "")
        # 将从工具调用读取工具参数保存到 `raw_args`。
        raw_args = call.get("args")
        # 将`raw_args if isinstance(raw_args, dict) else {}`保存到 `args`。
        args = raw_args if isinstance(raw_args, dict) else {}

        # 调用 `add`。
        self.state.pending_tool_calls.add(call_id)
        # 等待异步结果：调用 `_emit`。
        await self._emit(
            # 文本 `tool_execution_start`。
            "tool_execution_start",
            # 传入工具调用标识：工具调用标识。
            tool_call_id=call_id,
            # 传入工具名称：名称。
            tool_name=name,
            # 传入工具参数：工具参数。
            args=args,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )

        # 将等待异步结果：调用 `before_tool_call`保存到 `reason`。
        reason = await self.extensions.before_tool_call(name, args)
        # 将`False`保存到 `is_error`。
        is_error = False
        # 只有满足 `reason` 才进入此分支。
        if reason:
            # 将将变量插入模板生成文本保存到 `result`。
            result = f"Blocked by extension: {reason}"
            # 将`True`保存到 `is_error`。
            is_error = True
        # 前面的条件不成立时执行此分支。
        else:
            # 将按键读取字典值，缺少该键时使用默认值保存到 `tool`。
            tool = self.tools_by_name.get(name)
            # 只有满足 `tool is None` 才进入此分支。
            if tool is None:
                # 将将变量插入模板生成文本保存到 `result`。
                result = f"Unknown tool: {name}"
                # 将`True`保存到 `is_error`。
                is_error = True
            # 前面的条件不成立时执行此分支。
            else:
                # 尝试执行下方逻辑，发生异常时转交对应处理分支。
                try:
                    # 将等待异步结果：等待模型或异步工具完成调用保存到 `raw_result`。
                    raw_result = await tool.ainvoke(args)
                    # 将调用 `_content_text`保存到 `result`。
                    result = _content_text(raw_result)
                # 捕获 `Exception`，按此分支处理。
                except Exception as exc:  # tool errors become tool results, not loop crashes
                    # 将将变量插入模板生成文本保存到 `result`。
                    result = f"Tool error ({type(exc).__name__}): {exc}"
                    # 将`True`保存到 `is_error`。
                    is_error = True

        # 将等待异步结果：调用 `after_tool_call`保存到 `result`。
        result = await self.extensions.after_tool_call(name, args, result, is_error)
        # 调用 `discard`。
        self.state.pending_tool_calls.discard(call_id)
        # 把元素追加到列表或事件日志。
        self.tool_calls.append({
            # 在当前字典中设置工具调用标识：工具调用标识。
            "tool_call_id": call_id,
            # 在当前字典中设置名称：名称。
            "name": name,
            # 在当前字典中设置工具参数：工具参数。
            "args": args,
            # 在当前字典中设置`is_error`：`is_error`。
            "is_error": is_error,
            # 在当前字典中设置`result_preview`：从结果取`:300`。
            "result_preview": result[:300],
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
        # 等待异步结果：调用 `_emit`。
        await self._emit(
            # 文本 `tool_execution_end`。
            "tool_execution_end",
            # 传入工具调用标识：工具调用标识。
            tool_call_id=call_id,
            # 传入工具名称：名称。
            tool_name=name,
            # 传入`is_error`：`is_error`。
            is_error=is_error,
            # 传入`result_preview`：从结果取`:300`。
            result_preview=result[:300],
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
        # 向调用方返回将工具结果关联到对应调用，交回模型。
        return ToolMessage(content=result, tool_call_id=call_id, name=name or None)

    # 定义异步函数 `run`。
    async def run(self, query: str) -> dict[str, Any]:
        # 只有满足 `self.state.is_running` 才进入此分支。
        if self.state.is_running:
            # 报告当前流程无法继续的原因。
            raise RuntimeError("Agent 正在运行，请等待当前任务结束")
        # 将`True`保存到 `self.state.is_running`。
        self.state.is_running = True
        # 将文本 ``保存到 `final_reply`。
        final_reply = ""

        # 尝试执行下方逻辑，发生异常时转交对应处理分支。
        try:
            # 等待异步结果：调用 `_emit`。
            await self._emit("agent_start")
            # 将构造用户消息保存到 `user_message`。
            user_message = HumanMessage(content=query)
            # 将消息持久化为一条会话记录。
            self.session.append_message(user_message)
            # 等待异步结果：调用 `_emit`。
            await self._emit("message_start", role="user")
            # 等待异步结果：调用 `_emit`。
            await self._emit("message_end", role="user")

            # 遍历 `range(1, self.max_turns + 1)`，当前元素赋给 `turn`。
            for turn in range(1, self.max_turns + 1):
                # 将模型轮次保存到 `self.state.turn`。
                self.state.turn = turn
                # 等待异步结果：调用 `_emit`。
                await self._emit("turn_start", turn=turn)

                # Rebuild from the active session branch before every model request.
                # 从当前会话分支重新投影消息，分支以外的历史不会进入本轮上下文。
                context_messages = self.session.build_context_messages()
                # 声明请求消息列表的类型，初始值由构造列表给出。
                request_messages: list[BaseMessage] = [
                    # 传入正文：`self`的系统提示词。
                    SystemMessage(content=self.system_prompt),
                    # `*context_messages`。
                    *context_messages,
                # 结束当前参数列表或数据容器，回到外层表达式。
                ]
                # 让扩展加工本轮请求副本，再发送给模型。
                request_messages = await self.extensions.augment_context(request_messages)
                # 将等待异步结果：调用 `_stream_assistant`保存到 `assistant_message`。
                assistant_message = await self._stream_assistant(request_messages)
                # 将助手原始回答或工具调用保存到当前会话分支。
                self.session.append_message(assistant_message)

                # 将`getattr(assistant_message, 'tool_calls', None) or []`保存到 `calls`。
                calls = getattr(assistant_message, "tool_calls", None) or []
                # 只有满足 `not calls` 才进入此分支。
                if not calls:
                    # 将调用 `_content_text`保存到 `final_reply`。
                    final_reply = _content_text(assistant_message.content)
                    # 等待异步结果：调用 `_emit`。
                    await self._emit("turn_end", turn=turn, tool_result_count=0)
                    # 退出最内层循环，转到循环后的逻辑。
                    break

                # Pi defaults to parallel tool execution. gather() returns results
                # in source order even though tool_execution_end events occur on completion.
                # 将等待异步结果：并发等待多个协程并按输入顺序收集结果保存到 `tool_results`。
                tool_results = await asyncio.gather(
                    # `*(self._execute_tool(call) for call in calls)`。
                    *(self._execute_tool(call) for call in calls)
                # 结束当前参数列表或数据容器，回到外层表达式。
                )
                # 遍历 `tool_results`，当前元素赋给 `tool_result`。
                for tool_result in tool_results:
                    # 将消息持久化为一条会话记录。
                    self.session.append_message(tool_result)

                # 等待异步结果：调用 `_emit`。
                await self._emit(
                    # 文本 `turn_end`。
                    "turn_end",
                    # 传入模型轮次：模型轮次。
                    turn=turn,
                    # 传入工具结果数量：计算元素或字符数量。
                    tool_result_count=len(tool_results),
                # 结束当前参数列表或数据容器，回到外层表达式。
                )
            # 前面的条件不成立时执行此分支。
            else:
                # 将将变量插入模板生成文本保存到 `final_reply`。
                final_reply = (
                    # 将变量插入模板生成文本。
                    f"达到最大执行轮数 {self.max_turns}，请检查工具结果后继续提问。"
                # 结束当前参数列表或数据容器，回到外层表达式。
                )

            # 等待异步结果：调用 `_emit`。
            await self._emit("agent_end", turn=self.state.turn)
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置最终回答：`final_reply`。
                "reply": final_reply,
                # 在当前字典中设置事件列表：`self`的事件列表。
                "events": self.events,
                # 在当前字典中设置工具工具调用列表：`self`的工具工具调用列表。
                "tool_calls": self.tool_calls,
                # 在当前字典中设置会话：调用 `describe`。
                "session": self.session.describe(),
            # 结束当前参数列表或数据容器，回到外层表达式。
            }
        # 捕获 `Exception`，按此分支处理。
        except Exception as exc:
            # 等待异步结果：调用 `_emit`。
            await self._emit(
                # 文本 `agent_error`。
                "agent_error",
                # 传入`error_type`：调用 `type`的`__name__`。
                error_type=type(exc).__name__,
                # 传入消息：转换为字符串。
                message=str(exc),
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 把当前异常继续向上传递。
            raise
        # 无论前面成功或失败都执行下方清理。
        finally:
            # 将`False`保存到 `self.state.is_running`。
            self.state.is_running = False
