# 从用户只问一次、模型却需要两轮回答的例子开始。
"""先读 Agent.runLoop。模型这次是要你帮它做事，还是已经能回答用户了？"""
from __future__ import annotations  # 类型说明可以稍后解析，不影响先读运行流程。

import asyncio  # 模型同时要两份资料时，可以一起查。
import uuid  # 工具请求没有带编号时，用它补一个便于追踪的编号。
from dataclasses import dataclass, field  # 把本次提问的轮数和未完成的操作放在一起管理。
from datetime import datetime, timezone  # 给每个事件标上统一时间，方便对照执行顺序。
from typing import Any  # 不同工具返回的内容格式可能不同。

from langchain_core.messages import (  # 下面几种消息帮助模型分清是谁说的话。
    AIMessage,  # 模型完整的一次答复，也可能包含工具请求。
    HumanMessage,  # 用户在 Swagger 提交的问题。
    SystemMessage,  # 本轮的工作要求，例如允许在哪个目录写文件。
    ToolMessage,  # 程序查到资料后，用这类消息把结果带给模型。
)
from langchain_core.tools import BaseTool  # 运行器可以用相同方式调用读文件、写笔记和查资料的工具。

from .extensions import ExtensionRunner  # 工具执行前后的检查交给扩展统一安排。
from .session import SessionManager  # 每轮问答都从同一个会话取历史，再把新消息存回去。
from app.debug import log

# 模型有时同时返回文字和其他内容。这里挑出可以显示给用户的部分。
def extractTextContent(content: Any) -> str:
    if isinstance(content, str):  # 大多数工具直接交回一段话。
        return content  # 这时保留原文即可，不必拆开再拼。
    if isinstance(content, list):  # 有些模型会把文字和其他材料分块交回来。
        return "\n".join(  # 把各段文字按原顺序分行展示。
            str(item.get("text", ""))  # 只取每一段里真正能阅读的部分。
            for item in content  # 依次检查每块内容，避免只保留最后一句。
            if isinstance(item, dict) and item.get("type") == "text"  # 跳过图片等非文字部分，工具请求也会单独处理。
        )
    return str(content)  # 数字等其他结果也转成能放进对话的文字。


# 每次提问都要有自己的一份运行进度。
@dataclass
# turn 统计问了模型几次，pending_tool_calls 记录哪些工具还没交回结果。
class AgentState:
    # 这里只跟踪这次任务，长期对话由 SessionManager 保存。
    """Small state snapshot similar to pi-agent-core's AgentState."""

    is_running: bool = False  # 防止同一个运行器同时处理两次提问。
    turn: int = 0  # 第一次请求模型算第 1 轮，拿到工具结果再问就算第 2 轮。
    pending_tool_calls: set[str] = field(default_factory=set)  # 两份资料同时查询时，哪份还没回来就保留哪个编号。


# 每次提问都会新建一个运行器。下次还能接着聊，靠的是 session 里存下的消息。
class Agent:
    # 看当前进度找运行器，找上次说过的话则要看会话。
    """Stateful loop wrapper; the SessionManager remains the canonical transcript."""

    # 模型拿到的是工具说明。真正执行时，程序还要按名字找到对应的 Python 函数。
    def __init__(
        self,  # 下面这些设置都属于本次运行的助手。
        model: Any,  # 负责决定该查资料还是直接回答的模型。
        session: SessionManager,  # 保存用户、模型和工具之间来往的消息。
        tools: list[BaseTool],  # 模型起初可以使用的读写和查询能力。
        system_prompt: str,  # 每轮都要提醒模型遵守的工作要求。
        extensions: ExtensionRunner,  # 负责临时补充要求、记录过程和拦截不合适的操作。
        max_turns: int = 6,  # 默认最多问模型六轮，避免一直重复尝试。
    ):
        self.model = model  # 保留原来的模型配置，后面会另行准备可以选工具的版本。
        self.session = session  # 本轮查到的资料和下一轮读取的历史要用同一个会话。
        # 例如扩展提供的 inspect_pi_extension 也要列入可用工具。
        self.tools = extensions.getActiveTools(tools)
        # 模型只说工具名，程序靠这份对应关系找到实际函数。
        self.tools_by_name = {tool.name: tool for tool in self.tools}
        self.bound_model = model.bind_tools(self.tools)  # 把工具说明告诉模型，真正打开文件仍然由程序来做。
        self.system_prompt = system_prompt  # 每轮重新准备消息时，都要把工作要求放在前面。
        self.extensions = extensions  # 保留同一组扩展，才能从开始到结束连续记录。
        self.max_turns = max_turns  # 每次循环前都要知道还有多少次请求模型的机会。
        self.state = AgentState()  # 一次新的提问从第零轮、没有待办工具开始。
        self.events: list[dict[str, Any]] = []  # 完整记录问题从收到到答完经历了哪些步骤。
        self.tool_calls: list[dict[str, Any]] = []  # 只想看查了什么、写了什么时，可以单独翻这份清单。

    # 主流程。用户只问了一次，但模型可能要先看资料、再写文件、最后才能回答。
    async def runLoop(self) -> str:
        # 每走一轮就问一次模型。工具查到的资料要等下一轮才会交给它。
        for turn in range(1, self.max_turns + 1):
            self.state.turn = turn  # 后面即使中途停止，也能知道已经问了模型几轮。
            # 在 Swagger 搜 turn_start，可以数出模型被问了几次。
            await self.emit("turn_start", turn=turn)

            # 每次都重新读对话，才能看到上一轮刚查到的资料。
            messages = self.session.buildSessionContext()
            # 在对话前面放好助手的工作要求，比如只能往练习目录写文件。
            messages.insert(0, SystemMessage(content=self.system_prompt))
            # 扩展可以临时提醒模型还有哪些工具可用。这句提醒不会写进聊天记录。
            messages = await self.extensions.emitContext(messages)
            # cd：调用大模型异步流式返回数据，没有调用工具
            reply = await self.streamAssistantResponse(messages)  # 等这一轮的回答收齐，才能判断它有没有提出工具请求。
            # 先记下模型提出的要求。稍后工具交回结果时，才能看出它回答的是哪次请求。
            self.session.appendMessage(reply)

            # 模型没再请程序帮忙，就把这次回答交给用户。
            if not reply.tool_calls:
                await self.emit("turn_end", turn=turn, tool_result_count=0)  # 用零条工具结果标明这轮直接给出了回答。
                return extractTextContent(reply.content)  # 外层 prompt 会把这段文字放进接口的 reply 字段。

            # 比如模型同时要读两份笔记，程序可以一起读，等两份都拿到再继续。
            results = await asyncio.gather(*(self.runToolCall(call) for call in reply.tool_calls))
            for result in results:  # 同时查了几份资料，就要逐份交回，不能只保留最后一份。
                # 这一步把原文放进会话。下一轮开头的 buildSessionContext 就能读到它。
                self.session.appendMessage(result)
            # 结果都存好以后再标记本轮结束，下一轮就能读到它们。
            await self.emit("turn_end", turn=turn, tool_result_count=len(results))

        # 如果最后一轮模型还在要求查资料，就先停下来，避免一直请求模型。
        return f"达到最大执行轮数 {self.max_turns}，请检查工具结果后继续提问。"

    # 例如一次读文件会留下开始和结束两条记录。扩展当场收到通知，Swagger 在最后看到整份记录。
    async def emit(self, event_type: str, **payload: Any) -> None:
        event = {  # 同一件事只准备一份记录，给扩展和 Swagger 共用。
            "type": event_type,  # 例如 tool_execution_start 表示某个工具开始干活了。
            "timestamp": datetime.now(timezone.utc).isoformat(),  # 所有记录使用同一时区，跨机器查看也能比较时间。
            **payload,  # 不同事件补充不同细节，例如轮数或文件路径。
        }
        self.events.append(event)  # 等整次提问完成时，接口会把这份记录一起返回。
        await self.extensions.emit(event)  # 扩展现在就能收到通知，不必等到最后一轮。

    # 一次回答可能分很多小段传过来。文字可以边收边记录，工具参数要拼完整才能用。
    async def streamAssistantResponse(self, messages: list[Any]) -> AIMessage:
        # 文字片段可以先展示，工具请求要等参数收齐才能执行。
        """Collect provider chunks while exposing text deltas as lifecycle events."""
        await self.emit("message_start", role="assistant")  # 先标明这次开始说话的是模型。
        aggregate: Any = None  # 用来拼接后面陆续到达的内容，开始时还没收到第一段。

        async for chunk in self.bound_model.astream(messages):  # 一边等待新片段，一边处理已经收到的内容。
            # 假如文件名分两段传来，只保留最后一段就不知道该打开哪个文件了。
            aggregate = chunk if aggregate is None else aggregate + chunk
            delta = extractTextContent(getattr(chunk, "content", ""))  # 本次只取刚到的文字，避免把前面的话又记一遍。
            if delta:  # 有些片段只带工具参数，没有可展示的文字。
                await self.emit("message_update", delta=delta)  # 让看事件记录的人知道模型刚刚又说了哪几个字。

        if aggregate is None:  # 如果连一段消息都没收到，就没法判断模型是否答完。
            raise RuntimeError("模型没有返回任何内容")  # 把异常交给调用方，避免把空响应当成成功。

        if isinstance(aggregate, AIMessage):  # 拼好的片段和一次给出的完整消息都属于 AIMessage，可直接沿用。
            message = aggregate  # langchain-core 1.x 中 AIMessageChunk 是 AIMessage 的子类，无需转换。
        else:  # 其他模型可能用自己的格式包装回答。
            message = AIMessage(  # 把运行器需要的两部分整理成统一格式。
                content=extractTextContent(getattr(aggregate, "content", "")),  # 即使没附带文字，也可能有下面的工具请求。
                tool_calls=getattr(aggregate, "tool_calls", []),  # 没提出工具请求时用空清单，方便主循环判断是否结束。
            )

        if not isinstance(message, AIMessage):  # 如果转换后仍不是预期的消息格式，就只保留必要信息。
            message = AIMessage(  # 让后面的循环始终能从同一种消息里读数据。
                content=extractTextContent(getattr(message, "content", "")),  # 保留用户能看到的回答文字。
                tool_calls=getattr(message, "tool_calls", []),  # 同时保留还需要程序完成的事。
            )

        await self.emit(  # 这次模型已经说完，先记下它交代了几件事。
            "message_end",  # 一条消息结束后仍可能要继续查资料。
            role="assistant",  # 标明这条消息来自模型，和用户提问区分开。
            # 数量大于零时，通常接下来会看到工具开始执行。
            tool_call_count=len(getattr(message, "tool_calls", []) or []),
        )
        # log({'返回结果':message, 'stop': True})
        return message  # 把整个回答交给 runLoop，它需要同时看文字和工具请求。

    # 假如模型同时要求读两个文件，靠 call_id 才能分清哪份内容回答了哪次请求。
    async def runToolCall(self, call: dict[str, Any]) -> ToolMessage:
        call_id = str(call.get("id") or uuid.uuid4().hex)  # 后面无论成功还是失败，都用这个编号把结果和请求配成一对。
        name = str(call.get("name") or "")  # 比如模型给出 read，就去找读文件的函数。
        raw_args = call.get("args")  # 模型可能同时交代文件路径、正文等具体要求。
        args = raw_args if isinstance(raw_args, dict) else {}  # 如果参数格式不对，就让工具按缺少参数的情况处理。

        self.state.pending_tool_calls.add(call_id)  # 先记下哪个请求还没交回结果，方便同时跟踪多次调用。
        await self.emit(  # 在检查权限之前留下记录，即使被拦住也能看到这次尝试。
            "tool_execution_start",  # 表示工具请求刚开始处理，还不能据此认定操作成功。
            tool_call_id=call_id,  # 例如同时读两篇笔记，可以靠这个编号跟到其中一篇。
            tool_name=name,  # 方便在事件里看出这次是读还是写。
            args=args,  # 留下模型当时要求的内容，方便核对它有没有选错文件。
        )

        # 扩展可以在文件被修改之前叫停。返回的原因也要告诉模型，让它有机会换个办法。
        reason = await self.extensions.emitToolCall(name, args)
        is_error = False  # 下面遇到拒绝、找不到工具或运行出错时，都会把这次记为失败。
        if reason:  # 扩展给出拒绝理由时，不会再执行实际工具。
            result = f"Blocked by extension: {reason}"  # 让模型知道是哪条检查没通过，下一轮可以换一种做法。
            is_error = True  # 这条操作会在 Swagger 里显示为失败。
        else:  # 扩展没有阻止，接下来还要确认工具确实存在。
            tool = self.tools_by_name.get(name)  # 例如把模型给的 read 对应到本机的读文件函数。
            if tool is None:  # 模型有时会说出并未安装的工具名。
                result = f"Unknown tool: {name}"  # 把它说错的名字带回去，方便下一轮改正。
                is_error = True  # 没找到工具也要留下失败记录。
            else:  # 找到了对应的函数，才可以尝试执行。
                try:  # 比如文件可能刚被移走，读操作仍有可能失败。
                    # 到这里才真的调用工具。失败时把原因带回下一轮，模型仍有机会纠正文件名。
                    raw_result = await tool.ainvoke(args)
                    result = extractTextContent(raw_result)  # 让下一轮模型能直接阅读工具交回的内容。
                # 一次工具失败也能成为下一轮的线索，模型可以据此换个办法。
                except Exception as exc:
                    # 带上错误类型和原因，区分文件不存在和路径不允许等情况。
                    result = f"Tool error ({type(exc).__name__}): {exc}"
                    is_error = True  # 让扩展和前端都知道这次没有办成。

        # 成功、失败和被拦截的尝试都会经过这里，所以审计记录里也能看到没写成的操作。
        result = await self.extensions.emitToolResult(name, args, result, is_error)
        self.state.pending_tool_calls.discard(call_id)  # 失败也算收到了答复，这个编号不用再等了。
        self.tool_calls.append({  # 把每次尝试记到接口的 tool_calls 中，方便事后核对。
            "tool_call_id": call_id,  # 用它找到会话里的原始请求和对应回执。
            "name": name,  # 显示本次尝试使用的工具。
            "args": args,  # 例如读的是哪篇笔记，写的是哪段文字。
            "is_error": is_error,  # 前端可以用它直接筛出失败的操作。
            "result_preview": result[:300],  # 只留一小段预览，避免长笔记把记录挤满。
        })
        await self.emit(  # 除了汇总清单，按时间排列的事件里也要记下完成时刻。
            "tool_execution_end",  # 知道这次尝试已经结束，是否成功还要看 is_error。
            tool_call_id=call_id,  # 拿它和开始事件配对，即使多个工具交错完成也能认出来。
            tool_name=name,  # 只看结束事件也能知道是哪种操作。
            is_error=is_error,  # 失败时提醒阅读者查看下面的原因。
            result_preview=result[:300],  # 给扩展和查看事件的人一段简短结果。
        )
        # 给模型的是完整结果。上面只截取前 300 个字符，方便人在 Swagger 里快速查看。
        return ToolMessage(content=result, tool_call_id=call_id, name=name or None)

    # HTTP 请求从这里进来。记下用户的问题后，交给上面的 runLoop。
    async def prompt(self, query: str) -> dict[str, Any]:
        if self.state.is_running:  # 如果上次提问还在执行，就不能让另一份问题共用这份进度。
            raise RuntimeError("Agent 正在运行，请等待当前任务结束")  # 提醒调用者等待，避免两次回答混在一起。
        self.state.is_running = True  # 从这里开始，到最后清理为止，这个运行器都在忙。

        try:  # 即使中途报错，也要记下发生了什么并把运行器恢复到可用状态。
            await self.emit("agent_start")  # 这是整次提问的起点，里面可以有多个 turn_start。
            # 用户只问了一次，所以只在循环外记一次。后面每轮接着补模型的要求和工具的回答。
            user_message = HumanMessage(content=query)
            self.session.appendMessage(user_message)  # 先保存问题，第一轮调用模型时才能从会话里读到它。
            await self.emit("message_start", role="user")  # 在事件里标明轮到用户发言。
            await self.emit("message_end", role="user")  # 用户的问题一次就收齐了，可以开始请模型处理。

            # 用户的问题已经记好了。接下来由 runLoop 反复问模型，直到能给出答案或用完轮数。
            final_reply = await self.runLoop()

            await self.emit("agent_end", turn=self.state.turn)  # 所有轮次结束后，记录本次总共问了模型几次。
            return {  # 前端既能直接显示回答，也能展开过程逐步查看。
                "reply": final_reply,  # 页面上最先展示的答案或停止提示。
                "events": self.events,  # 按时间回看这次问答经过了哪些步骤。
                "tool_calls": self.tool_calls,  # 单独查看模型实际尝试过哪些操作。
                "session": self.session.describe(),  # 下一次追问前，可以看当前分支接到了哪一句。
            }
        except Exception as exc:  # 整次任务无法继续时，把原因也通知扩展。
            await self.emit(  # 留下失败时的线索，便于查出停在了哪里。
                "agent_error",  # 区分整次任务中断和单个工具失败。
                error_type=type(exc).__name__,  # 用错误类别帮助判断是配置还是运行过程出了问题。
                message=str(exc),  # 保留具体原因，方便定位到哪一步。
            )
            raise  # 让接口知道任务没有正常结束，由它返回错误响应。
        finally:  # 不管正常答完还是中途失败，都要做最后的清理。
            self.state.is_running = False  # 释放本次占用，避免后面一直提示任务还在运行。
