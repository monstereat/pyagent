"""从 ReactLoopAgent.turn 开始读。先看怎么做完一份报告，再看最下面的插件如何把这些能力装到一起。"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any
from uuid import uuid4

from .context import Context, PluginContext, PluginManager
from .session import Session, SessionStore
from .tools import (
    APPROVED_ONCE,
    APPROVED_SESSION,
    APPROVED_PERMANENT,
    ApprovalService,
    ToolDefinition,
    ToolExecutor,
    ToolRegistry,
    ToolRuntime,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DATA_ROOT = PROJECT_ROOT / ".tmp" / "deepseek-harness-demo"
REPORT_ROOT = DATA_ROOT / "reports"


# 用固定剧本代替线上模型，方便每次都复现同一个审批过程。
class FakeLLM:
    """Deterministic adapter. ``fail_on`` simulates a transient request error."""

    def __init__(self, fail_on: set[str] | None = None):
        self.fail_on = fail_on or set()
        self.calls = 0

    # 看已经拿到了哪些工具结果，就能决定下一句该说什么。
    async def complete(
        self, messages: list[dict[str, Any]], tool_schemas: list[dict[str, Any]]
    ) -> dict[str, Any]:
        self.calls += 1
        tool_results = {
            message["name"]: message
            for message in messages
            if message["role"] == "tool"
        }
        if "read_sales_data" in self.fail_on and "read_sales_data" not in tool_results:
            raise RuntimeError("模拟 LLM 请求失败")

        # 没看过销售数据，先请程序去查。
        if "read_sales_data" not in tool_results:
            return {
                "content": "",
                "tool_calls": [{
                    "id": uuid4().hex,
                    "name": "read_sales_data",
                    "args": {},
                }],
            }

        # 已经拿到数据，但还没收到写文件的回执。这里仅提出写入要求。
        if "write_report" not in tool_results:
            sales = tool_results["read_sales_data"]["content"]
            report = (
                "# 本周销售分析\n\n## 证据\n"
                f"{sales}\n\n## 建议\n"
                "优先检查重点商品的流量、转化率和库存情况，再决定是否调整价格。\n"
            )
            return {
                "content": "",
                "tool_calls": [{
                    "id": uuid4().hex,
                    "name": "write_report",
                    "args": {"content": report},
                }],
            }

        # 即使模型写好了正文，也要看工具回执才能告诉用户是否保存成功。
        write_result = tool_results["write_report"]
        if write_result["is_error"]:
            return {
                "content": "销售分析已经完成，但报告写入未执行。原因：" + write_result["content"],
                "tool_calls": [],
            }

        return {
            "content": "销售分析已经完成，报告已写入本地学习目录。" + write_result["content"],
            "tool_calls": [],
        }


# 不同插件可以各写一段要求，发给模型前再按约定顺序拼起来。
class SystemPrompt:
    """Ordered sections + strict variable interpolation, assembled per scope."""

    def __init__(self) -> None:
        self._sections: list[tuple[int, str]] = []
        self._variables: dict[str, str] = {}

    def section(self, order: int, text: str) -> None:
        self._sections.append((order, text))
        self._sections.sort(key=lambda item: item[0])

    def variable(self, name: str, value: str) -> None:
        self._variables[name] = value

    # 例如先拼出包含占位符的说明，最后再填上这次运行的具体值。
    def assemble(self, scope: str | None = None) -> str:
        text = "\n\n".join(body for _, body in self._sections)
        for name, value in self._variables.items():
            text = text.replace("{{" + name + "}}", value)
        return text


# 这里只检查本机目录，没有启动隔离容器。
class Sandbox:
    """Minimal write sandbox seam: only paths under the allowed root are writable."""

    def __init__(self, allowed_root: Path):
        self.allowed_root = allowed_root.resolve()

    # 判断最终位置，防止目录名看似相近却写到其他地方。
    def allowWrite(self, path: Path) -> bool:
        try:
            resolved = path.resolve()
        except OSError:
            return False
        return resolved == self.allowed_root or self.allowed_root in resolved.parents


@dataclass
# 给输入标明来源，方便在会话记录里区分最初提问和中途补充。
class InboxItem:
    kind: str  # initial | steer | inject
    content: str
    requestId: str | None = None


# 一次循环只做一类事。要么处理上次留下的工具请求，要么让模型决定下一步。
class ReactLoopAgent:
    """Queue-driven turn/step state machine fed by an inbox."""

    def __init__(
        self,
        llm: FakeLLM,
        tools: ToolRegistry,
        tool_runtime: ToolRuntime,
        events: Any,
        system_prompt: SystemPrompt,
        max_steps: int = 8,
    ) -> None:
        self.llm = llm
        self.tools = tools
        self.tool_runtime = tool_runtime
        self.events = events
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.inbox: asyncio.Queue[InboxItem] = asyncio.Queue()
        # 排队时还没写入聊天记录，先记住请求编号，避免双击发送同一句话。
        self.queuedIds: set[str] = set()

    # 追加的要求和最初提问共用一个队列，不会替用户批准等待中的操作。
    def steer(self, content: str, requestId: str | None = None) -> None:
        """Queue a steering input (higher priority intent)."""
        self.inbox.put_nowait(InboxItem("steer", content, requestId))

    # queue 表示按顺序处理下一条提问。这个小示例用同一个队列收两种消息。
    def followup(self, content: str, requestId: str) -> None:
        self.inbox.put_nowait(InboxItem("queue", content, requestId))

    # 第一次运行时，用户的问题也是从这里进来的。
    def inject(self, content: str) -> None:
        """Queue a plain injected message."""
        self.inbox.put_nowait(InboxItem("inject", content))

    # 暂时没有新消息也不必等，模型可能正等着读工具结果。
    def claim(self) -> InboxItem | None:
        try:
            return self.inbox.get_nowait()
        except asyncio.QueueEmpty:
            return None

    # 工具刚交卷，模型还欠用户一句回答。往回找最近一条决定对话走向的消息。
    @staticmethod
    def needsModel(session: Session) -> bool:
        """The model must run again if the latest assistant message requested
        tools and their results are now available to continue the turn."""
        for event in reversed(session.events):
            if event["type"] == "assistant/message":
                return bool(event["data"].get("tool_calls"))
            if event["type"] in {"user/message", "input/rejected"}:
                return False
        return False

    # 暂停时也得让前端知道在等什么。pending_approval 会列出那次还没完成的调用。
    def snapshot(self, session: Session, status: str) -> dict[str, Any]:
        assistant_messages = [
            message for message in session.deriveMessages()
            if message["role"] == "assistant" and message["content"]
        ]
        pending = session.pendingToolCalls()
        return {
            "session_id": session.session_id,
            "status": status,
            "reply": assistant_messages[-1]["content"] if assistant_messages else "",
            "pending_approval": pending[0] if status == "waiting_approval" and pending else None,
            "messages": session.deriveMessages(),
            "events": session.events,
        }

    # 模型出错时给插件一次做决定的机会，只有明确要求重试才会重新请求。
    async def requestModel(
        self, session: Session, scope: str | None
    ) -> dict[str, Any]:
        messages = [
            {"role": "system", "content": self.system_prompt.assemble(scope)},
            *session.deriveMessages(),
        ]
        while True:
            try:
                return await self.llm.complete(messages, self.tools.schemas(scope))
            except Exception as exc:
                action = await self.events.waterfall(
                    "agent/request-error",
                    {"session_id": session.session_id, "error": exc},
                    terminal=lambda v: {"action": "abort"},
                )
                if action.get("action") == "retry":
                    continue
                raise

    # 主流程。每一步先翻记录。如果模型刚要了一份数据，就查数据；拿到结果后才再问模型。
    async def turn(self, session: Session, agent_scope: str | None = None) -> dict[str, Any]:
        self.events.emit("agent/turn-start", {"session_id": session.session_id})
        for step in range(1, self.max_steps + 1):
            session.append("step/start", {"step": step})
            self.events.emit("agent/step-start", {"session_id": session.session_id, "step": step})

            pending = session.pendingToolCalls()
            if pending:
                status = await self.executeToolBatch(session, pending, agent_scope, step)
            else:
                status = await self.step(session, agent_scope)

            # 写文件还没获准，先把编号交给用户。审批回来后仍能找到同一条请求。
            if status == "waiting_approval":
                return self.snapshot(session, status)
            session.append("step/end", {"step": step})
            if status != "continue":
                break
        else:
            status = "max_steps"

        session.append("turn/end", {"status": status})
        if status == "completed":
            self.events.emit("agent/turn-end", {"session_id": session.session_id, "status": status})
        return self.snapshot(session, status)

    # 读销售数据会直接拿到结果。写报告可能先停住，只有真正收到回执才记 tool/result。
    async def executeToolBatch(self, session, pending, agent_scope, step):
        for call in pending:
            outcome = await self.tool_runtime.execute(call, scope=agent_scope)
            if outcome["status"] == "approval_required":
                session.append("approval/requested", {
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "reason": outcome["content"],
                })
                session.append("step/paused", {"step": step})
                return "waiting_approval"

            session.append("tool/result", outcome)
            self.events.emit("agent/tool-result", outcome)
        return "continue"

    # 没有新问题时，模型也可能正等着看刚查到的销售数据。
    async def step(self, session, agent_scope):
        item = self.claim()
        if item is not None:
            data = {"content": item.content, "kind": item.kind}
            if item.requestId:
                # 处理过的消息由会话文件记住，重启后也能识别重复提交。
                data["requestId"] = item.requestId
                self.queuedIds.discard(item.requestId)
            session.append("user/message", data)
        elif not self.needsModel(session):
            return "idle"

        admitted = await self.events.waterfall(
            "agent/pre-step",
            {"session_id": session.session_id, "input": item},
            terminal=lambda v: v,
        )
        if admitted.get("rejected"):
            session.append("input/rejected", {"reason": admitted.get("reason")})
            return "continue"

        response = await self.requestModel(session, agent_scope)
        tool_calls = response.get("tool_calls", [])
        session.append(
            "assistant/message",
            {"content": response.get("content", ""), "tool_calls": tool_calls},
        )
        for call in tool_calls:
            session.append("tool/call", call)

        # 提出工具请求后要再走一步。直接给出文字答案，任务就结束了。
        return "continue" if tool_calls else "completed"


# 接口只需要会话编号。这里负责找到上一次使用的运行器和历史。
class AgentRegistry:
    """Public Agent-facing service; a factory delegate supplies loop instances,
    and each agent runs in its own forked context."""

    def __init__(
        self,
        sessions: SessionStore,
        approvals: ApprovalService,
        events: Any,
        root_context: Context,
    ) -> None:
        self.sessions = sessions
        self.approvals = approvals
        self.events = events
        self.root_context = root_context
        self._factory: Any = None
        self._loops: dict[str, ReactLoopAgent] = {}
        self._agent_contexts: dict[str, Context] = {}

    # 等负责模型循环的插件准备好，再告诉这里怎样创建运行器。
    def setFactory(self, factory: Any) -> None:
        if self._factory is not None:
            raise RuntimeError("ReactLoopAgent factory 已经注册")
        self._factory = factory

    # 正在使用的运行器还保留着排队的输入，尽量沿用它。
    def getDriver(self, session_id: str) -> ReactLoopAgent:
        if session_id in self._loops:
            return self._loops[session_id]
        if self._factory is None:
            raise RuntimeError("没有可用的 ReactLoopAgent factory")
        self._loops[session_id] = self._factory(session_id)
        return self._loops[session_id]

    # 新问题开一段独立会话，之后的审批和追问都靠这个编号找回来。
    async def create(self) -> Session:
        session = self.sessions.create()
        # 插件用 onSerial 订阅，所以这里也按顺序通知它们，等它们处理完再启动任务。
        await self.events.serial("agent/created", {"session_id": session.session_id})
        agent_ctx = self.root_context.fork()
        self._agent_contexts[session.session_id] = agent_ctx
        self.getDriver(session.session_id)
        return session

    # 原来的 /run 帮你把“新建会话”和“开始提问”连着做完。
    async def run(self, query: str) -> dict[str, Any]:
        session = await self.create()
        loop = self.getDriver(session.session_id)
        loop.inject(query)
        return await loop.turn(session, agent_scope=session.session_id)

    # DSH 用 sessionId 找对话，用 requestId 区分这次提问和上次提问。
    async def prompt(self, sessionId: str, requestId: str, mode: str, text: str):
        session = self.sessions.open(sessionId)
        loop = self.getDriver(sessionId)
        # 同一次发送即使重试，也只交给模型一次。
        if requestId in loop.queuedIds or any(
            event["type"] == "user/message" and event["data"].get("requestId") == requestId
            for event in session.events
        ):
            return
        loop.queuedIds.add(requestId)
        if mode == "steer":
            loop.steer(text, requestId)
        else:
            loop.followup(text, requestId)
        # 正在等待批准时，先保留新消息。审批后再由同一个助手取出。
        if not session.pendingToolCalls():
            await loop.turn(session, agent_scope=sessionId)

    # 先排队再继续处理。前面的写文件还没批，新要求就得等。
    async def steer(self, session_id: str, content: str) -> dict[str, Any]:
        session = self.sessions.open(session_id)
        loop = self.getDriver(session_id)
        loop.steer(content)
        return await loop.turn(session, agent_scope=session_id)

    # 同意与拒绝的共同点是都要让原来那次请求有下文。
    async def approve(self, session_id: str, approve: bool, level: str = APPROVED_ONCE) -> dict[str, Any]:
        session = self.sessions.open(session_id)
        pending = session.pendingToolCalls()
        if not pending:
            raise ValueError("当前 Session 没有等待审批的工具调用")

        # 一次只处理排在最前面的工具请求。
        call = pending[0]
        session.append("approval/decided", {
            "tool_call_id": call["id"],
            "decision": "approve" if approve else "reject",
            "level": level if approve else None,
        })

        # 同意时留下许可，让工具自己来取。拒绝时直接记一条失败结果，防止下一轮又去写。
        if approve:
            self.approvals.grant(call["id"], level)
        else:
            session.append("tool/result", {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": "用户拒绝了这次写操作。",
                "status": "rejected",
                "is_error": True,
            })

        loop = self.getDriver(session_id)
        return await loop.turn(session, agent_scope=session_id)

    # 查看历史不需要再次运行模型。
    def inspect(self, session_id: str) -> dict[str, Any]:
        return self.sessions.open(session_id).toDict()



# 提供保存和打开会话的能力。
class SessionPlugin:
    name = "session-jsonl"
    inject: tuple[str, ...] = ()

    def apply(self, ctx: PluginContext) -> None:
        ctx.provide("sessions", SessionStore(DATA_ROOT / "sessions"))
        ctx.onParallel("session/flush", lambda _: None)


# 这里可以让假模型故意出错，用来观察插件如何处理失败。
class ModelPlugin:
    name = "fake-llm-provider"
    inject: tuple[str, ...] = ()

    class Config:
        fail_on: set[str] = set()

    def apply(self, ctx: PluginContext) -> None:
        fail_on = getattr(ctx.config, "fail_on", set())
        ctx.provide("llm", FakeLLM(fail_on=fail_on))


# 多个插件都能往发给模型的说明里补充内容。
class SystemPromptPlugin:
    name = "system-prompt"
    inject: tuple[str, ...] = ()

    def apply(self, ctx: PluginContext) -> None:
        prompt = SystemPrompt()
        prompt.section(0, "你是一个严谨的销售分析助手。")
        prompt.section(10, "只依据工具返回的数据分析，不要编造。")
        prompt.variable("model", "fake-llm")
        ctx.provide("system_prompt", prompt)


# 两个工具的区别看 effect。查销售额只读数据，保存报告会改动本机文件。
class ToolsPlugin:
    name = "tool-registry"
    inject: tuple[str, ...] = ()

    def apply(self, ctx: PluginContext) -> None:
        registry = ToolRegistry()
        registry.register(ToolDefinition(
            name="read_sales_data",
            description="读取本 Demo 内置的模拟销售数据。",
            effect="read",
            handler=lambda args: {
                "week_sales": 9.2,
                "change_percent": -18,
                "note": "商品 A 销量下降 25%，商品 B 库存不足。",
            },
            output_schema={"type": "object"},
            render=lambda args, value: (
                f"本周销售额 {value['week_sales']} 万元，环比 {value['change_percent']}%；{value['note']}"
            ),
            concurrency_safe=lambda args: True,
            parameters={"type": "object", "properties": {}},
        ))
        registry.register(ToolDefinition(
            name="write_report",
            description="把分析报告写入本地学习目录；这是写操作，需要审批。",
            effect="write",
            handler=self.writeReport,
            output_schema={"type": "object"},
            render=lambda args, value: f"报告路径：{value['path']}",
            parameters={
                "type": "object",
                "properties": {"content": {"type": "string"}},
                "required": ["content"],
            },
        ))
        ctx.provide("tools", registry)
        ctx.provide("tool_runtime", ToolRuntime(registry, ctx.events))

    # 真正写文件的地方。模型只提供正文，目录和文件名由程序决定。
    @staticmethod
    def writeReport(args: dict[str, Any]) -> dict[str, Any]:
        REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        report_path = REPORT_ROOT / f"{uuid4().hex}.md"
        report_path.write_text(args["content"], encoding="utf-8")
        return {"path": str(report_path.relative_to(PROJECT_ROOT))}


# 审批规则放在插件中，模型无需自己判断有没有权限。
class ApprovalPlugin:
    name = "one-shot-approval"
    inject = ("tool_runtime", "tools")

    def apply(self, ctx: PluginContext) -> None:
        approvals = ApprovalService()
        ctx.provide("approval", approvals)

        # 请求写入时先查许可。没拿到就停在这里，读操作可以继续。
        async def approvalGate(decision: dict[str, Any], next_: Any) -> Any:
            definition = decision["definition"]
            call = decision["call"]
            if definition.effect == "write":
                verdict = approvals.ask(call["id"])
                if verdict not in {APPROVED_ONCE, APPROVED_SESSION, APPROVED_PERMANENT}:
                    return {
                        **decision,
                        "allowed": False,
                        "needs_approval": True,
                        "reason": "该工具会产生写入副作用，需要对这一次调用单独审批。",
                    }
            return await next_(decision)

        ctx.onWaterfall("tools/pre-execute", approvalGate)


# 审批同意后，仍要检查保存位置。
class SandboxPlugin:
    name = "sandbox"
    inject = ("tool_runtime",)

    def apply(self, ctx: PluginContext) -> None:
        sandbox = Sandbox(REPORT_ROOT)
        ctx.provide("sandbox", sandbox)

        # 示例中的写入目录固定为 REPORT_ROOT，模型不能自选目录。
        def writeGuard(decision: dict[str, Any]) -> str | None:
            definition = decision["definition"]
            if definition.effect == "write":
                if not sandbox.allowWrite(REPORT_ROOT):
                    return "写入目标不在沙箱允许目录内"
            return None

        runtime: ToolRuntime = ctx.require("tool_runtime")
        runtime.guard(writeGuard)


# 先把创建会话、追加要求和审批这几个入口交给路由。
class AgentApiPlugin:
    name = "agent-api"
    inject = ("sessions", "approval")

    def apply(self, ctx: PluginContext) -> None:
        agents = AgentRegistry(
            sessions=ctx.require("sessions"),
            approvals=ctx.require("approval"),
            events=ctx.events,
            root_context=ctx.parent,
        )
        ctx.provide("agents", agents)
        ctx.onSerial("agent/created", lambda payload: payload)


# 这里才决定每段会话具体使用哪个模型、哪些工具。
class AgentLoopPlugin:
    name = "agent-loop-driver"
    inject = ("agents", "llm", "tools", "tool_runtime", "system_prompt")

    def apply(self, ctx: PluginContext) -> None:
        llm = ctx.require("llm")
        tools = ctx.require("tools")
        tool_runtime = ctx.require("tool_runtime")
        system_prompt = ctx.require("system_prompt")
        agents: AgentRegistry = ctx.require("agents")

        # 各会话有自己的输入队列，插件提供的工具可以共用。
        def factory(session_id: str) -> ReactLoopAgent:
            return ReactLoopAgent(
                llm=llm,
                tools=tools,
                tool_runtime=tool_runtime,
                events=ctx.events,
                system_prompt=system_prompt,
            )

        agents.setFactory(factory)


# 接口可以按名字取服务，整个示例结束时也能统一卸载插件。
class HarnessRuntime:
    def __init__(self, context: Context, manager: PluginManager) -> None:
        self.context = context
        self.manager = manager

    def service(self, key: str) -> Any:
        return self.context.get(key)

    def dispose(self) -> None:
        self.manager.dispose()


# 想自己换模型，先在这里找 ModelPlugin。插件依赖如何安排，见 context.py 的 mount。
def buildRuntime() -> HarnessRuntime:
    context = Context()
    manager = PluginManager(context)

    manager.mount([
        AgentLoopPlugin(),
        AgentApiPlugin(),
        SandboxPlugin(),
        ApprovalPlugin(),
        ToolsPlugin(),
        SystemPromptPlugin(),
        ModelPlugin(),
        SessionPlugin(),
    ])
    return HarnessRuntime(context, manager)


@lru_cache(maxsize=1)
# 多次 HTTP 请求共用这一套插件，审批时才能找回之前排队的输入。
def getRuntime() -> HarnessRuntime:
    return buildRuntime()
