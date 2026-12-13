# 从底部 run 开始读。模型提出工具请求后，程序执行它并把结果写回历史，然后模型才有依据继续回答。
"""Pi-inspired Agent Loop: model request -> tool execution -> next turn."""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 让等待中的操作交出执行机会，其他任务可以继续。
import asyncio
# 为不同任务生成独立编号，后续用编号关联请求和结果。
import uuid
# 用字段描述一份记录，Python 会自动生成接收这些字段的构造方法。
from dataclasses import dataclass, field
# 给记录加上带时区的时间，便于按时间追踪一次运行。
from datetime import datetime, timezone
# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any

# 区分用户文字、模型回复片段、完整回复和工具结果。
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
# 让不同来源的工具可以放在同一份清单中。
from langchain_core.tools import BaseTool

# 扩展通过这个入口加入工具、补充提示或拦截写入。
from .extensions import ExtensionRegistry
# 通过会话编号打开已保存的历史，供下一次请求继续使用。
from .session import SessionStore


# 把回复片段和工具结果统一整理为文字。
def _content_text(content: Any) -> str:
    # 普通文字已经可以直接展示。
    if isinstance(content, str):
        # 保留原始换行和空格。
        return content
    # 模型也可能返回多个不同类型的内容块。
    if isinstance(content, list):
        # 只抽取文本块，按原顺序拼接。
        return "\n".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
    # 其他对象先转成可展示的文字。
    return str(content)


# 根据下面的字段自动创建初始化方法。
@dataclass
# 记录当前运行到哪里，长期历史另由 SessionStore 保存。
class AgentState:
    """Small state snapshot similar to pi-agent-core's AgentState."""

    # 防止同一个运行器同时开始两次请求。
    is_running: bool = False
    # 还没请求模型时记为第 0 轮。
    turn: int = 0
    # 每个实例单独创建集合，记下已开始但还没交回结果的调用编号。
    pending_tool_calls: set[str] = field(default_factory=set)


# 协调一次用户提问中的多轮模型请求与工具执行。
class PiAgentRuntime:
    """Stateful loop wrapper; the SessionStore remains the canonical transcript."""

    # 先安装本次需要的工具和扩展，再等待用户问题。
    def __init__(
        self,
        model: Any,
        session: SessionStore,
        tools: list[BaseTool],
        system_prompt: str,
        extensions: ExtensionRegistry,
        max_turns: int = 6,
    ):
        # 保留未绑定工具的模型对象。
        self.model = model
        # 历史交给会话管理，换一次请求也能继续。
        self.session = session
        # 先把扩展提供的工具合进内置清单。
        self.tools = extensions.build_tools(tools)
        # 按名字索引，模型说要 read 时能找到对应函数。
        self.tools_by_name = {tool.name: tool for tool in self.tools}
        # 把可选名称和参数格式告诉模型，这一步不会真正执行工具。
        self.bound_model = model.bind_tools(self.tools)
        # 保留基础要求，每轮都从这一版开始加临时提示。
        self.system_prompt = system_prompt
        # 事件通知和工具检查都经过同一组扩展。
        self.extensions = extensions
        # 限制这次最多向模型提问几轮。
        self.max_turns = max_turns
        # 轮数和未完成调用只属于当前运行器。
        self.state = AgentState()
        # 按发生顺序收集过程，结束后一次返回给 Swagger。
        self.events: list[dict[str, Any]] = []
        # 单独收集工具结果，方便直接检查有没有实际执行。
        self.tool_calls: list[dict[str, Any]] = []

    # 运行器每到一个关键步骤就从这里发通知。
    async def _emit(self, event_type: str, **payload: Any) -> None:
        # 把事件类型、发生时间和这次特有的字段放在一起。
        event = {
            "type": event_type,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            **payload,
        }
        # 留一份给接口最终展示。
        self.events.append(event)
        # 同时通知扩展，让它在任务执行中就能观察事件。
        await self.extensions.emit(event)

    # 一边收模型发来的片段，一边拼出能执行的完整回答。
    async def _stream_assistant(self, messages: list[Any]) -> AIMessage:
        """Collect provider chunks while exposing text deltas as lifecycle events."""
        # 先通知扩展模型开始回答。
        await self._emit("message_start", role="assistant")
        # 尚未收到片段时没有可合并的内容。
        aggregate: Any = None

        # 异步等下一段文字或工具参数到达。
        async for chunk in self.bound_model.astream(messages):
            # 首段作为起点，后续用消息对象的加法合并文字和分段到达的工具参数。
            aggregate = chunk if aggregate is None else aggregate + chunk
            # 单独取本次新增的文字，避免重复显示以前的段落。
            delta = _content_text(getattr(chunk, "content", ""))
            # 有些片段只有工具参数，不产生文本更新。
            if delta:
                # 只把新文字交给事件监听者，HTTP 仍在最后统一返回。
                await self._emit("message_update", delta=delta)

        # 一个片段都没收到就无法判断模型想做什么。
        if aggregate is None:
            # 让外层按执行失败处理，避免当成空回答结束。
            raise RuntimeError("模型没有返回任何内容")

        # 拼好的对象可能仍是流式片段类型。
        if isinstance(aggregate, AIMessageChunk):
            # 转换成可写入会话的完整消息。
            message = aggregate.to_message()
        # 有的模型适配器已经直接返回完整消息。
        elif isinstance(aggregate, AIMessage):
            # 无需再次拼装。
            message = aggregate
        # 兼容其他带正文和工具参数的返回对象。
        else:
            # 保留回复文字和工具调用，两者都要交给下一步。
            message = AIMessage(
                content=_content_text(getattr(aggregate, "content", "")),
                tool_calls=getattr(aggregate, "tool_calls", []),
            )

        # 再检查转换后的类型是否符合历史存储要求。
        if not isinstance(message, AIMessage):
            # 统一成助手消息，后面的流程就能用同一套读取方式。
            message = AIMessage(
                content=_content_text(getattr(message, "content", "")),
                tool_calls=getattr(message, "tool_calls", []),
            )

        # 通知监听者本轮回答结束，并附上提出的工具数量。
        await self._emit(
            "message_end",
            role="assistant",
            tool_call_count=len(getattr(message, "tool_calls", []) or []),
        )
        # 让主循环决定执行工具还是直接结束。
        return message

    # 处理一次工具请求，即使失败也给模型一条对应回执。
    async def _execute_tool(self, call: dict[str, Any]) -> ToolMessage:
        # 优先用原编号，缺失时补一个编号供本次追踪。
        call_id = str(call.get("id") or uuid.uuid4().hex)
        # 取模型选中的工具名称，用它查找对应函数。
        name = str(call.get("name") or "")
        # 先看模型提交了什么参数。
        raw_args = call.get("args")
        # 工具要求按字段传参，格式不符时交给后续校验处理。
        args = raw_args if isinstance(raw_args, dict) else {}

        # 记为执行中，直到拿到成功或失败结果。
        self.state.pending_tool_calls.add(call_id)
        # 通知扩展这一次尝试的名字、编号和参数。
        await self._emit(
            "tool_execution_start",
            tool_call_id=call_id,
            tool_name=name,
            args=args,
        )

        # 先等扩展判断能否执行，例如写入是否超出范围。
        reason = await self.extensions.before_tool_call(name, args)
        # 后续如果被拦截或报错，再把标记改为失败。
        is_error = False
        # 扩展给出拒绝原因时，不能继续调用函数。
        if reason:
            # 将原因写成模型能读懂的回执。
            result = f"Blocked by extension: {reason}"
            # 审计记录里也要标出这次未成功。
            is_error = True
        # 扩展没有拦截才去找工具。
        else:
            # 按模型给出的名字取装配好的对象。
            tool = self.tools_by_name.get(name)
            # 模型也可能请求了根本没注册的工具。
            if tool is None:
                # 告诉模型哪个名字无法识别。
                result = f"Unknown tool: {name}"
                # 区分工具不存在和工具正常返回的文本。
                is_error = True
            # 找到对应函数后尝试实际执行。
            else:
                # 单次工具报错不应让整次对话丢失。
                try:
                    # 异步等待工具校验参数并完成操作。
                    raw_result = await tool.ainvoke(args)
                    # 把返回对象整理为模型可以阅读的文字。
                    result = _content_text(raw_result)
                # 工具出现异常时仍然需要给这次请求配一条回执。
                except Exception as exc:  # tool errors become tool results, not loop crashes
                    # 保留异常类型和原因，模型才能据此调整下一步。
                    result = f"Tool error ({type(exc).__name__}): {exc}"
                    # 在追踪记录中标明失败。
                    is_error = True

        # 无论成功失败，都让扩展最后查看或调整结果。
        result = await self.extensions.after_tool_call(name, args, result, is_error)
        # 本次已有明确答复，从等待集合移除。
        self.state.pending_tool_calls.discard(call_id)
        # 给 Swagger 留下调用参数和最多 300 个字符的结果预览。
        self.tool_calls.append({
            "tool_call_id": call_id,
            "name": name,
            "args": args,
            "is_error": is_error,
            "result_preview": result[:300],
        })
        # 通知监听者工具已结束，多个工具可能按不同顺序完成。
        await self._emit(
            "tool_execution_end",
            tool_call_id=call_id,
            tool_name=name,
            is_error=is_error,
            result_preview=result[:300],
        )
        # 用原请求编号关联完整结果，模型下一轮才知道这是哪次的答复。
        return ToolMessage(content=result, tool_call_id=call_id, name=name or None)

    # 从这里跟一次提问，直到模型不再请求工具或用完轮数。
    async def run(self, query: str) -> dict[str, Any]:
        # 防止同一个运行器把两次提问混到一起。
        if self.state.is_running:
            # 提醒调用者先等上一轮结束。
            raise RuntimeError("Agent 正在运行，请等待当前任务结束")
        # 从这里开始占用当前运行器。
        self.state.is_running = True
        # 稍后由模型最终答复或轮数上限提示填入。
        final_reply = ""

        # 不论成功还是异常，退出时都要解除运行标记。
        try:
            # 告诉扩展新任务开始了。
            await self._emit("agent_start")
            # 把接口传来的问题标明为用户发言。
            user_message = HumanMessage(content=query)
            # 先写入当前分支，接下来构建上下文时才能看到它。
            self.session.append_message(user_message)
            # 记录用户消息开始，供扩展跟踪。
            await self._emit("message_start", role="user")
            # 用户问题已完整收到，所以可立刻标记结束。
            await self._emit("message_end", role="user")

            # 每轮问模型一次，最多执行配置允许的轮数。
            for turn in range(1, self.max_turns + 1):
                # 保存当前轮数，结束时可以回报总轮次。
                self.state.turn = turn
                # 在事件中标出本轮起点。
                await self._emit("turn_start", turn=turn)

                # 每轮重新读当前分支，才能看到上一轮刚写入的工具结果。
                context_messages = self.session.build_context_messages()
                # 把角色要求放最前面，后面接摘要和可见历史。
                request_messages: list[BaseMessage] = [
                    SystemMessage(content=self.system_prompt),
                    *context_messages,
                ]
                # 让扩展最后补充临时说明，不把这些说明写回会话树。
                request_messages = await self.extensions.augment_context(request_messages)
                # 等模型把本轮回答和工具参数都发完。
                assistant_message = await self._stream_assistant(request_messages)
                # 必须先保存工具请求，稍后的回执才有对应的上一条记录。
                self.session.append_message(assistant_message)

                # 没有工具调用时统一按空列表处理。
                calls = getattr(assistant_message, "tool_calls", None) or []
                # 不再要求任何工具，说明模型准备直接回答问题。
                if not calls:
                    # 拿出用户最终要看的回答。
                    final_reply = _content_text(assistant_message.content)
                    # 标记这一轮没有执行工具。
                    await self._emit("turn_end", turn=turn, tool_result_count=0)
                    # 跳出循环，跳过下面只在耗尽轮数时运行的 else。
                    break

                # 同时启动本轮所有工具，gather 等全部完成，按传入顺序交回结果。
                tool_results = await asyncio.gather(
                    *(self._execute_tool(call) for call in calls)
                )
                # 按原请求顺序保存，和实际完成先后可以不同。
                for tool_result in tool_results:
                    # 下一轮模型会从会话里读到这条回执。
                    self.session.append_message(tool_result)

                # 记录本轮收到了多少个工具结果，随后再次请求模型。
                await self._emit(
                    "turn_end",
                    turn=turn,
                    tool_result_count=len(tool_results),
                )
            # Python 的 for 循环正常用完轮数且没有 break 时走这里。
            else:
                # 明确告诉用户任务因达到上限而停下，避免把中间结果当最终回答。
                final_reply = (
                    f"达到最大执行轮数 {self.max_turns}，请检查工具结果后继续提问。"
                )

            # 记录整次提问结束以及总共走了几轮。
            await self._emit("agent_end", turn=self.state.turn)
            # 把最终答复、本轮事件、工具轨迹和完整会话视图一起交回接口。
            return {
                "reply": final_reply,
                "events": self.events,
                "tool_calls": self.tool_calls,
                "session": self.session.describe(),
            }
        # 运行器本身出错时仍通知扩展。
        except Exception as exc:
            # 在审计事件里保留异常类型和原因。
            await self._emit(
                "agent_error",
                error_type=type(exc).__name__,
                message=str(exc),
            )
            # 继续把原异常交给接口层转换为 HTTP 错误。
            raise
        # 即使上面已经返回或抛错，这一步也会执行。
        finally:
            # 解除占用，避免运行器一直被当作忙碌。
            self.state.is_running = False
