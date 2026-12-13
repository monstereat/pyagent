# 先看底部 build_runtime 装配服务，再沿 AgentRegistry.run 和 AgentLoop.run 追踪一次提问。
# 下方英文说明提到的写入检查，在这份实现里由 SandboxPlugin 直接登记 write_guard 完成。
"""Plugin composition, a queue-driven AgentLoop, scoped agents, and seams.

DSH teaching points wired here (on top of the earlier version):

- ``inject`` + ``Config`` plugins, nested ``Context.fork`` per agent.
- ``SystemPrompt`` assembled from ordered sections + variables.
- ``AgentRegistry`` is a factory delegate, not a loop store; each agent gets a
  forked ``agent.ctx`` scope.
- The ``AgentLoop`` is a turn/step state machine fed by an inbox (``steer`` /
  ``inject``), with ``agent/pre-step`` and ``agent/request-error`` waterfalls.
- Approval is an ``ApprovalService`` seam; a monotonic guard and a sandbox
  ``fs/write-intent`` guard sit on the tool pipeline.
- Tools use the value/content output contract and declare concurrency safety.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用异步队列暂存还没轮到处理的输入。
import asyncio
# 用字段描述一份记录，Python 会自动生成接收这些字段的构造方法。
from dataclasses import dataclass, field
# 缓存创建好的对象，后续请求可以复用同一个实例。
from functools import lru_cache
# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path
# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any
# 为每次新建的记录分配独立编号，方便后面按编号找回。
from uuid import uuid4

# 上下文保存服务，插件管理器按依赖安排它们的安装顺序。
from .context import Context, PluginContext, PluginManager
# Session 记录一段任务，SessionStore 负责按编号创建和重新打开。
from .session import Session, SessionStore
# 引入工具声明、执行流程和审批许可，插件稍后将它们连接起来。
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

# 以源码所在目录定位项目根目录。
PROJECT_ROOT = Path(__file__).resolve().parents[3]
# 把运行中的文件独立放在临时学习目录。
DATA_ROOT = PROJECT_ROOT / ".tmp" / "deepseek-harness-demo"
# 审批通过的报告统一写到这里。
REPORT_ROOT = DATA_ROOT / "reports"


# 用固定规则模拟模型，反复练习审批流程也无需消耗模型额度。
class FakeLLM:
    """Deterministic adapter. ``fail_on`` simulates a transient request error."""

    # 可以在本地测试中指定哪个环节模拟失败。
    def __init__(self, fail_on: set[str] | None = None):
        # 默认不会主动模拟故障。
        self.fail_on = fail_on or set()
        # 统计这个模型实例被询问的次数。
        self.calls = 0

    # 输入与普通模型相似，这个示例只根据已有工具结果决定下一步。
    async def complete(
        self, messages: list[dict[str, Any]], tool_schemas: list[dict[str, Any]]
    ) -> dict[str, Any]:
        # 包括失败的请求也计入次数。
        self.calls += 1
        # 按工具名查找已有结果，后出现的同名记录会覆盖较早的。
        tool_results = {
            message["name"]: message
            for message in messages
            if message["role"] == "tool"
        }
        # 测试可以在首次取得销售数据前模拟网络请求异常。
        if "read_sales_data" in self.fail_on and "read_sales_data" not in tool_results:
            # 让外面的请求错误处理流程接手。
            raise RuntimeError("模拟 LLM 请求失败")

        # 还没有销售证据时先申请读取。
        if "read_sales_data" not in tool_results:
            # 先给出工具请求，实际数据要由运行器读取。
            return {
                "content": "",
                "tool_calls": [{
                    "id": uuid4().hex,
                    "name": "read_sales_data",
                    "args": {},
                }],
            }

        # 有了销售数据但还没有报告写入回执。
        if "write_report" not in tool_results:
            # 取工具已经整理好的销售说明。
            sales = tool_results["read_sales_data"]["content"]
            # 在本地把销售资料和建议拼成报告草稿。
            report = (
                "# 本周销售分析\n\n## 证据\n"
                f"{sales}\n\n## 建议\n"
                "优先检查重点商品的流量、转化率和库存情况，再决定是否调整价格。\n"
            )
            # 只提出写入请求，此处尚未创建文件。
            return {
                "content": "",
                "tool_calls": [{
                    "id": uuid4().hex,
                    "name": "write_report",
                    "args": {"content": report},
                }],
            }

        # 拿到写操作的最终结果后就能给出答复。
        write_result = tool_results["write_report"]
        # 被人拒绝或执行出错时都不能宣称保存成功。
        if write_result["is_error"]:
            # 说明未执行的原因，不再请求其他工具。
            return {
                "content": "销售分析已经完成，但报告写入未执行。原因：" + write_result["content"],
                "tool_calls": [],
            }

        # 成功时把工具返回的路径带给用户。
        return {
            "content": "销售分析已经完成，报告已写入本地学习目录。" + write_result["content"],
            "tool_calls": [],
        }


# 允许多个模块分别贡献一段模型开场说明。
class SystemPrompt:
    """Ordered sections + strict variable interpolation, assembled per scope."""

    # 把固定段落与稍后替换的变量分开准备。
    def __init__(self) -> None:
        # 每段都有排序号，避免依赖插件安装先后。
        self._sections: list[tuple[int, str]] = []
        # 按变量名保存需要插入的实际文字。
        self._variables: dict[str, str] = {}

    # 添加一项要求时可以指定展示先后。
    def add_section(self, order: int, text: str) -> None:
        # 将顺序号与对应文字放在一起。
        self._sections.append((order, text))
        # 按顺序号从小到大排列，角色设定可排在具体要求之前。
        self._sections.sort(key=lambda item: item[0])

    # 为提示中的占位名字指定实际值。
    def set_variable(self, name: str, value: str) -> None:
        # 同一名字以最后一次设置为准。
        self._variables[name] = value

    # 准备本轮实际发送的系统说明，当前实现各范围共用一版。
    def assemble(self, scope: str | None = None) -> str:
        # 先按顺序用空行连接各段。
        text = "\n\n".join(body for _, body in self._sections)
        # 逐个处理已登记的变量。
        for name, value in self._variables.items():
            # 例如模板中有双花括号包住的 model 才会替换。
            text = text.replace("{{" + name + "}}", value)
        # 把完整文字交给组装模型请求的代码。
        return text


# 这里只检查本地写入目录，不提供进程隔离。
class Sandbox:
    """Minimal write sandbox seam: only paths under the allowed root are writable."""

    # 初始化时选定一个允许保存报告的范围。
    def __init__(self, allowed_root: Path):
        # 先解析真实目录，后续比较使用同一基准。
        self.allowed_root = allowed_root.resolve()

    # 询问一个目标能否落在指定范围内。
    def allow_write(self, path: Path) -> bool:
        # 解析路径本身可能因文件系统问题失败。
        try:
            # 展开相对路径和链接再比较真实位置。
            resolved = path.resolve()
        # 无法确认最终位置时保守处理。
        except OSError:
            # 不允许写入无法确认的目标。
            return False
        # 允许根目录本身和它下面的路径，不能仅靠字符串前缀判断。
        return resolved == self.allowed_root or self.allowed_root in resolved.parents


# 自动生成接收输入类型和正文的构造方法。
@dataclass
# 队列里的一条待处理输入。
class InboxItem:
    # 标明是普通投入还是后续追加的指令。
    kind: str  # initial | steer | inject
    # 下一步将作为用户消息写入会话的正文。
    content: str


# 每一步优先补完工具调用，然后才处理新问题或让模型继续。
class AgentLoop:
    """Queue-driven turn/step state machine fed by an inbox."""

    # 把运行需要的能力从外面交进来，循环本身不负责安装插件。
    def __init__(
        self,
        llm: FakeLLM,
        tools: ToolRegistry,
        tool_runtime: ToolRuntime,
        events: Any,
        system_prompt: SystemPrompt,
        max_steps: int = 8,
    ) -> None:
        # 决定什么时候需要再次问模型。
        self.llm = llm
        # 提供当前范围的工具说明。
        self.tools = tools
        # 工具是否能执行由这套检查流程决定。
        self.tool_runtime = tool_runtime
        # 将关键时刻通知给外部插件。
        self.events = events
        # 每次提问前组装模型要遵循的规则。
        self.system_prompt = system_prompt
        # 限制一次推进能走多少步，防止一直请求工具。
        self.max_steps = max_steps
        # 每个循环有自己的先进先出队列，未取出的输入只在内存中。
        self.inbox: asyncio.Queue[InboxItem] = asyncio.Queue()

    # 给已有任务追加一条调整方向的要求。
    def steer(self, content: str) -> None:
        """Queue a steering input (higher priority intent)."""
        # 直接排到队尾，标签说明来源，不会抢占已经开始的模型请求。
        self.inbox.put_nowait(InboxItem("steer", content))

    # 发送普通输入，新任务的第一条问题也用这个方法。
    def inject(self, content: str) -> None:
        """Queue a plain injected message."""
        # 和追加指令共用同一个队列，区别在记录的类型。
        self.inbox.put_nowait(InboxItem("inject", content))

    # 尝试取出最早还未处理的一条输入。
    def _pop_input(self) -> InboxItem | None:
        # 不等待用户再次发言，队列空时要能继续检查工具结果。
        try:
            # 取到后就从队列移除，避免下一步重复处理。
            return self.inbox.get_nowait()
        # 目前没有新的问题。
        except asyncio.QueueEmpty:
            # 让循环判断要继续请求模型还是进入空闲。
            return None

    # 判断只依赖会话资料，不需要读运行器的其他配置。
    @staticmethod
    # 没有新输入时，看看上次模型是否还等工具结果。
    def _needs_model(session: Session) -> bool:
        """The model must run again if the latest assistant message requested
        tools and their results are now available to continue the turn."""
        # 从最新事件往前找最近一次关键决定。
        for event in reversed(session.events):
            # 找到助手消息时，先看它是最终回答还是要求工具协助。
            if event["type"] == "assistant/message":
                # 有调用就需要把结果再送回模型总结。
                return bool(event["data"].get("tool_calls"))
            # 遇到更新的用户消息或拒绝记录就不再回看更早的助手请求。
            if event["type"] in {"user/message", "input/rejected"}:
                # 以前的工具请求不能作为本轮继续的理由。
                return False
        # 没有找到待续的对话。
        return False

    # 在暂停或结束时整理接口返回值。
    def _snapshot(self, session: Session, status: str) -> dict[str, Any]:
        # 只取有正文的助手消息，跳过仅包含工具请求的空回答。
        assistant_messages = [
            message for message in session.derive_messages()
            if message["role"] == "assistant" and message["content"]
        ]
        # 找出已提出却没有回执的工具调用。
        pending = session.pending_tool_calls()
        # 展示当前状态、最近回答和轨迹，等审批时额外给出待确认的操作。
        return {
            "session_id": session.session_id,
            "status": status,
            "reply": assistant_messages[-1]["content"] if assistant_messages else "",
            "pending_approval": pending[0] if status == "waiting_approval" and pending else None,
            "messages": session.derive_messages(),
            "events": session.events,
        }

    # 统一准备模型输入和请求失败后的处理方式。
    async def _request(
        self, session: Session, scope: str | None
    ) -> dict[str, Any]:
        # 先放系统要求，再接从事件历史还原出来的对话。
        messages = [
            {"role": "system", "content": self.system_prompt.assemble(scope)},
            *session.derive_messages(),
        ]
        # 错误处理插件可要求再试，成功返回或抛错时才会退出。
        while True:
            # 一次请求既需要消息也需要模型可用的工具说明。
            try:
                # 按当前范围选择工具，与本轮消息一起提交。
                return await self.llm.complete(messages, self.tools.schemas(scope))
            # 模型调用失败时先让插件决定怎么处理。
            except Exception as exc:
                # 把异常交给错误处理器，没有插件接手就默认中止。
                action = await self.events.waterfall(
                    "agent/request-error",
                    {"session_id": session.session_id, "error": exc},
                    terminal=lambda v: {"action": "abort"},
                )
                # 只有插件明确要求重试才再发一次请求。
                if action.get("action") == "retry":
                    # 用同一份消息重新尝试。
                    continue
                # 没有重试决定时继续把原始错误交给调用方。
                raise

    # 一次调用推进到需要审批、已经结束或达到步数上限。
    async def run(self, session: Session, agent_scope: str | None = None) -> dict[str, Any]:
        # 给在线监听者发送本轮开始通知。
        self.events.emit("agent/turn-start", {"session_id": session.session_id})

        # 模型请求和执行工具分别占用步骤，默认最多 8 步。
        for step in range(1, self.max_steps + 1):
            # 写入文件，后来查询会话仍能看见这个步骤。
            session.append("step/start", {"step": step})
            # 同时通知当前进程里的事件监听者。
            self.events.emit("agent/step-start", {
                "session_id": session.session_id, "step": step,
            })

            # 从会话找出有请求、还没有结果的工具。
            pending = session.pending_tool_calls()
            # 恢复审批后也从这里继续，先处理已有请求。
            if pending:
                # 按原先发起顺序逐个尝试工具。
                for call in pending:
                    # 把权限检查和实际执行交给 ToolRuntime。
                    outcome = await self.tool_runtime.execute(call, scope=agent_scope)
                    # 工具要求人先作决定时暂停在这里。
                    if outcome["status"] == "approval_required":
                        # 记下具体调用编号、工具名称和要审批的原因。
                        session.append("approval/requested", {
                            "tool_call_id": call["id"],
                            "name": call["name"],
                            "reason": outcome["content"],
                        })
                        # 标明本步骤尚未完成。
                        session.append("step/paused", {"step": step})
                        # 把待审批操作返回 Swagger，不写入虚假的成功结果。
                        return self._snapshot(session, "waiting_approval")

                    # 已有确定结果后记入会话，后续不会再把它算作待办。
                    session.append("tool/result", outcome)
                    # 让插件看到实际结果。
                    self.events.emit("agent/tool-result", outcome)
                # 记录这一批工具已经处理完毕。
                session.append("step/end", {"step": step})
                # 进入下一步，重新按最新历史判断模型还需做什么。
                continue

            # 没有未完成的工具才会从队列取输入。
            item = self._pop_input()
            # 有新要求就把它并入对话。
            if item is not None:
                # 保存正文和来源，便于区分首次输入与 steer。
                session.append("user/message", {"content": item.content, "kind": item.kind})
            # 没新输入且上次回答也无需继续时可以停下。
            elif not self._needs_model(session):
                # 记下最后一个检查步骤已完成。
                session.append("step/end", {"step": step})
                # 标明当前只是暂时没有工作。
                session.append("turn/end", {"status": "idle"})
                # 交回空闲状态，不多请求一次模型。
                return self._snapshot(session, "idle")

            # 调用模型前先让插件决定是否接纳本步输入。
            admitted = await self.events.waterfall(
                "agent/pre-step",
                {"session_id": session.session_id, "input": item},
                terminal=lambda v: v,
            )
            # 插件可以根据输入要求停止本次处理。
            if admitted.get("rejected"):
                # 保留为什么拒绝，方便之后检查。
                session.append("input/rejected", {"reason": admitted.get("reason")})
                # 结束当前步骤，不能继续向模型提问。
                session.append("step/end", {"step": step})
                # 下一步还能处理队列里的其他内容。
                continue

            # 只有通过检查才会向模型请求下一步动作。
            response = await self._request(session, agent_scope)
            # 提取模型希望执行的操作，没有则按空清单处理。
            tool_calls = response.get("tool_calls", [])
            # 先记下完整助手发言，供以后还原模型对话。
            session.append(
                "assistant/message",
                {"content": response.get("content", ""), "tool_calls": tool_calls},
            )
            # 再把其中每项调用独立登记。
            for call in tool_calls:
                # 下一步据此查找尚未返回结果的请求。
                session.append("tool/call", call)

            # 没有请求新工具就说明模型已经作答。
            if not tool_calls:
                # 先完成当前步骤。
                session.append("step/end", {"step": step})
                # 结束的是本轮对话，写文件是否成功仍需看工具结果。
                session.append("turn/end", {"status": "completed"})
                # 通知外部插件这一轮正常结束。
                self.events.emit("agent/turn-end", {
                    "session_id": session.session_id, "status": "completed",
                })
                # 返回最终回复和可供核对的历史。
                return self._snapshot(session, "completed")

            # 仍有工具请求，结束本步后下一步会优先执行它们。
            session.append("step/end", {"step": step})

        # 走完整个循环仍没结束，记录因达到上限停止。
        session.append("turn/end", {"status": "max_steps"})
        # 返回明确的上限状态，避免误认为已完成。
        return self._snapshot(session, "max_steps")


# 对外统一提供开始、追加、审批和查看入口，具体怎么跑由循环负责。
class AgentRegistry:
    """Public Agent-facing service; a factory delegate supplies loop instances,
    and each agent runs in its own forked context."""

    # 准备各入口共用的会话、审批和插件环境。
    def __init__(
        self,
        sessions: SessionStore,
        approvals: ApprovalService,
        events: Any,
        root_context: Context,
    ) -> None:
        # 用它按编号找回历史。
        self.sessions = sessions
        # 让审批接口和执行前的检查读取同一份决定。
        self.approvals = approvals
        # 任务创建时通过它通知其他模块。
        self.events = events
        # 新任务会在这套公共服务下面建立自己的范围。
        self.root_context = root_context
        # 创建循环的方法稍后由驱动插件提供。
        self._factory: Any = None
        # 缓存会话对应的循环，保留同一进程里还在排队的输入。
        self._loops: dict[str, AgentLoop] = {}
        # 按会话保留独立环境，避免各任务共用一份局部配置。
        self._agent_contexts: dict[str, Context] = {}

    # 允许驱动插件告诉服务如何创建循环。
    def set_factory(self, factory: Any) -> None:
        # 已有实现时不接受第二份，避免执行方式被悄悄替换。
        if self._factory is not None:
            # 明确指出重复注册的位置。
            raise RuntimeError("AgentLoop factory 已经注册")
        # 只记住创建方法，等真正有任务时才调用。
        self._factory = factory

    # 为指定会话找一个能推进它的循环。
    def _driver(self, session_id: str) -> AgentLoop:
        # 同一进程中可能已经有运行器在管理该会话。
        if session_id in self._loops:
            # 复用它可以保留尚未处理的队列。
            return self._loops[session_id]
        # 首次创建前需要驱动插件提供方法。
        if self._factory is None:
            # 缺少执行能力时明确失败。
            raise RuntimeError("没有可用的 AgentLoop factory")
        # 按需创建循环，已有历史由调用者另行传入。
        return self._factory(session_id)

    # 第一次收到来自 Swagger 的问题时从这里开始。
    async def run(self, query: str) -> dict[str, Any]:
        # 新问题分配独立的会话文件。
        session = self.sessions.create()
        # 发出创建通知，带上以后追踪用的会话号。
        self.events.emit("agent/created", {"session_id": session.session_id})
        # 保留公共服务，同时允许当前任务有自己的配置。
        agent_ctx = self.root_context.fork()
        # 记住本次建立的子环境。
        self._agent_contexts[session.session_id] = agent_ctx
        # 通过已注册的方法取得循环。
        loop = self._driver(session.session_id)
        # 后续追加输入可以找到同一份队列。
        self._loops[session.session_id] = loop
        # 把用户问题作为第一条普通输入交给循环。
        loop.inject(query)
        # 按会话号选择工具范围，一直推进到暂停或结束。
        return await loop.run(session, agent_scope=session.session_id)

    # 让旧会话接收一条新要求。
    async def steer(self, session_id: str, content: str) -> dict[str, Any]:
        # 优先找回原运行器。
        loop = self._driver(session_id)
        # 标成追加指令排队，等未决工具先处理。
        loop.steer(content)
        # 从本地重新取得最新事件历史。
        session = self.sessions.open(session_id)
        # 再次运行循环，可能先返回等待审批。
        return await loop.run(session, agent_scope=session_id)

    # 处理用户对一项未决工具请求的决定。
    async def approve(self, session_id: str, approve: bool, level: str = APPROVED_ONCE) -> dict[str, Any]:
        # 先取回当时实际提出的操作。
        session = self.sessions.open(session_id)
        # 根据调用和结果的配对情况查待办。
        pending = session.pending_tool_calls()
        # 没有未决调用时不允许重复授予许可。
        if not pending:
            # 提醒调用者检查这个会话是否已经处理过。
            raise ValueError("当前 Session 没有等待审批的工具调用")

        # 本接口只处理最早尚无结果的一项。
        call = pending[0]
        # 先把人的选择和对应编号写进历史。
        session.append("approval/decided", {
            "tool_call_id": call["id"],
            "decision": "approve" if approve else "reject",
            "level": level if approve else None,
        })

        # 用户同意时还需要让执行器再次核对权限。
        if approve:
            # 仅给这个调用 ID 登记许可，真正的写入稍后发生。
            self.approvals.grant(call["id"], level)
        # 用户不同意就不用再执行原操作。
        else:
            # 直接生成拒绝回执，让模型知道为什么没有写出报告。
            session.append("tool/result", {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": "用户拒绝了这次写操作。",
                "status": "rejected",
                "is_error": True,
            })

        # 取得负责继续推进该会话的循环。
        loop = self._driver(session_id)
        # 同意时尝试执行，拒绝时让模型根据已有回执解释原因。
        return await loop.run(session, agent_scope=session_id)

    # 只查询进度，不向队列投递新消息。
    def inspect(self, session_id: str) -> dict[str, Any]:
        # 从最新日志推导可见消息和还没完成的调用。
        return self.sessions.open(session_id).to_dict()



# 负责给其他插件提供本地会话管理。
class SessionPlugin:
    # 在 /plugins 中按此名找到日志插件。
    name = "session-jsonl"
    # 日志可以独立创建，无需其他服务先装好。
    inject: tuple[str, ...] = ()

    # 进入安装过程时创建存储目录和服务。
    def apply(self, ctx: PluginContext) -> None:
        # 其他插件通过 sessions 名字取得这份存储。
        ctx.provide("sessions", SessionStore(DATA_ROOT / "sessions"))
        # 演示并发订阅入口，这个空回调本身不负责实际写盘。
        ctx.on_parallel("session/flush", lambda _: None)


# 把模拟模型以通用服务名提供给循环。
class ModelPlugin:
    # 插件名称明确告诉学习者这里使用模拟数据。
    name = "fake-llm-provider"
    # 可以在没有会话和工具时先安装。
    inject: tuple[str, ...] = ()

    # 插件管理器会用这个类型创建默认配置。
    class Config:
        # 测试时可以列出要模拟失败的步骤。
        fail_on: set[str] = set()

    # 根据本次配置创建模型实例。
    def apply(self, ctx: PluginContext) -> None:
        # 没有额外设置时让模拟流程正常执行。
        fail_on = getattr(ctx.config, "fail_on", set())
        # 调用方只通过 llm 找到模型，无需知道具体实现。
        ctx.provide("llm", FakeLLM(fail_on=fail_on))


# 集中准备发给模型的角色和回答要求。
class SystemPromptPlugin:
    # 在插件清单里标明提示词由谁提供。
    name = "system-prompt"
    # 提示词由本地文字组成，可以独立安装。
    inject: tuple[str, ...] = ()

    # 把角色、约束和变量逐项加入提示。
    def apply(self, ctx: PluginContext) -> None:
        # 创建一个按顺序保存段落的对象。
        prompt = SystemPrompt()
        # 先说明模型负责什么业务。
        prompt.add_section(0, "你是一个严谨的销售分析助手。")
        # 再规定回答应当以工具证据为准。
        prompt.add_section(10, "只依据工具返回的数据分析，不要编造。")
        # 登记供模板引用的变量，只有出现对应占位符才会替换。
        prompt.set_variable("model", "fake-llm")
        # 让循环可以在请求前取到组装好的提示。
        ctx.provide("system_prompt", prompt)


# 负责声明能查什么资料和可以进行哪些写入。
class ToolsPlugin:
    # 这个名字对应工具目录的安装者。
    name = "tool-registry"
    # 工具定义不依赖模型已经就绪。
    inject: tuple[str, ...] = ()

    # 在这里登记两个示例工具，并交给统一执行入口。
    def apply(self, ctx: PluginContext) -> None:
        # 先创建空目录，下面按名称逐个加入。
        registry = ToolRegistry()
        # 读取示例数据只返回固定值，render 再把数字翻成模型能读的文字。
        registry.register(ToolDefinition(
            name="read_sales_data",
            description="读取本 Demo 内置的模拟销售数据。",
            # 明确标为只读，审批检查不会在取销售数据时暂停。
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
            # 这个只读操作声明可以并发，当前示例循环仍然逐项执行。
            concurrency_safe=lambda args: True,
            parameters={"type": "object", "properties": {}},
        ))
        # 写报告的工具带有写入标记，执行前审批插件会据此暂停。
        registry.register(ToolDefinition(
            name="write_report",
            description="把分析报告写入本地学习目录；这是写操作，需要审批。",
            # 写入标记让审批插件能在实际保存报告前停下。
            effect="write",
            # 传给注册表的是函数本身，等通过检查后才会调用它。
            handler=self._write_report,
            output_schema={"type": "object"},
            render=lambda args, value: f"报告路径：{value['path']}",
            parameters={
                "type": "object",
                "properties": {"content": {"type": "string"}},
                "required": ["content"],
            },
        ))
        # 提供工具清单，供模型查询名称和参数。
        ctx.provide("tools", registry)
        # 把同一个目录交给执行器，保证名字对应实际函数。
        ctx.provide("tool_runtime", ToolRuntime(registry, ctx.events))

    # 文件写入只用传入参数和固定目录，无需保存插件实例。
    @staticmethod
    # 真正产生文件的是这个函数，前面的注册和审批都不会写文件。
    def _write_report(args: dict[str, Any]) -> dict[str, Any]:
        # 首次写入时创建本地报告目录。
        REPORT_ROOT.mkdir(parents=True, exist_ok=True)
        # 用新名字区分多次生成的报告。
        report_path = REPORT_ROOT / f"{uuid4().hex}.md"
        # 把已经准备好的报告正文写入磁盘。
        report_path.write_text(args["content"], encoding="utf-8")
        # 只给调用者项目内相对路径，便于定位报告。
        return {"path": str(report_path.relative_to(PROJECT_ROOT))}


# 在工具执行前检查写入是否已获得许可。
class ApprovalPlugin:
    # 在插件列表里标明负责单次审批的模块。
    name = "one-shot-approval"
    # 工具目录和执行器必须先安装。
    inject = ("tool_runtime", "tools")

    # 让审批接口和执行前的插件共用同一份许可表。
    def apply(self, ctx: PluginContext) -> None:
        # 这份许可记录只保存在当前进程中。
        approvals = ApprovalService()
        # 用户同意时，接口通过这个名字找到它。
        ctx.provide("approval", approvals)

        # 检查每次工具执行，必要时提前结束后续步骤。
        async def approval_gate(decision: dict[str, Any], next_: Any) -> Any:
            # 工具定义里标有读操作还是写操作。
            definition = decision["definition"]
            # 具体调用中带有这一次操作的唯一编号。
            call = decision["call"]
            # 读取数据可以直接继续，写入需要查授权。
            if definition.effect == "write":
                # 按编号询问许可，一次性决定在这一步被取走。
                verdict = approvals.ask(call["id"])
                # 只有三种已知的允许结果能够继续。
                if verdict not in {APPROVED_ONCE, APPROVED_SESSION, APPROVED_PERMANENT}:
                    # 把等待审批标记和原因交给循环，此时不再往下执行。
                    return {
                        **decision,
                        "allowed": False,
                        "needs_approval": True,
                        "reason": "该工具会产生写入副作用，需要对这一次调用单独审批。",
                    }
            # 把已经通过此项检查的调用送往下一项。
            return await next_(decision)

        # 登记在执行前的检查流程，所有经过该入口的工具都会先走这里。
        ctx.on_waterfall("tools/pre-execute", approval_gate)


# 给本地报告写入附加目录检查，范围仅限这个示例。
class SandboxPlugin:
    # 这里的名字表示路径检查服务，没有启动隔离容器。
    name = "sandbox"
    # 先等统一工具执行器就绪才有地方接入规则。
    inject = ("tool_runtime",)

    # 定义目录范围并安装检查方法。
    def apply(self, ctx: PluginContext) -> None:
        # 只允许使用指定的报告目录。
        sandbox = Sandbox(REPORT_ROOT)
        # 其他插件需要同样的判断时可以按名字取得它。
        ctx.provide("sandbox", sandbox)

        # 约定有拒绝理由时返回文字，没意见时返回 None。
        def write_guard(decision: dict[str, Any]) -> str | None:
            # 先看工具定义的操作类型。
            definition = decision["definition"]
            # 只有写入才用这项目录限制。
            if definition.effect == "write":
                # 这个示例核对的是固定报告目录，没有逐个解析任意工具参数中的路径。
                if not sandbox.allow_write(REPORT_ROOT):
                    # 返回说明让执行器中止本次操作。
                    return "写入目标不在沙箱允许目录内"
            # 该检查没有发现问题，仍需通过其他检查。
            return None

        # 找到所有工具共用的执行入口。
        runtime: ToolRuntime = ctx.require("tool_runtime")
        # 把目录限制加入最后的检查名单。
        runtime.add_guard(write_guard)


# 向 HTTP 路由提供统一的 Agent 操作入口。
class AgentApiPlugin:
    # 在安装清单里区分对外接口和内部驱动器。
    name = "agent-api"
    # 必须先有会话记录和审批服务。
    inject = ("sessions", "approval")

    # 把这两个依赖接到能操作 Agent 的服务上。
    def apply(self, ctx: PluginContext) -> None:
        # 从共享环境取得存储和审批对象，后续不同接口才能接续同一任务。
        agents = AgentRegistry(
            sessions=ctx.require("sessions"),
            approvals=ctx.require("approval"),
            events=ctx.events,
            root_context=ctx.parent,
        )
        # 路由通过 agents 这个名字取得操作入口。
        ctx.provide("agents", agents)
        # 这里仅登记 serial 模式的回调。创建任务时调用的是另一套 emit 方法，所以不会执行这条回调。
        ctx.on_serial("agent/created", lambda payload: payload)


# 负责把实际循环的创建方法交给 Agent 服务。
class AgentLoopPlugin:
    # 在 Swagger 中可核对它是否已完成安装。
    name = "agent-loop-driver"
    # 等模型、工具、执行器、提示和服务入口全部就绪。
    inject = ("agents", "llm", "tools", "tool_runtime", "system_prompt")

    # 一次取齐依赖，然后注册创建运行器的方法。
    def apply(self, ctx: PluginContext) -> None:
        # 模型负责根据历史决定下一步。
        llm = ctx.require("llm")
        # 工具目录负责说明有哪些能力。
        tools = ctx.require("tools")
        # 执行器负责实际检查和调用。
        tool_runtime = ctx.require("tool_runtime")
        # 取得模型在回答前要读的角色规则。
        system_prompt = ctx.require("system_prompt")
        # 取得面向接口的服务，稍后把创建方法交给它。
        agents: AgentRegistry = ctx.require("agents")

        # 每个会话新建一个循环，插件提供的依赖仍可重用。
        def factory(session_id: str) -> AgentLoop:
            # 新的循环有独立队列，使用前面取到的模型和工具。
            return AgentLoop(
                llm=llm,
                tools=tools,
                tool_runtime=tool_runtime,
                events=ctx.events,
                system_prompt=system_prompt,
            )

        # 这里只登记创建方法，有请求时才真正创建循环。
        agents.set_factory(factory)


# 安装完成后，对外提供查询服务和统一关闭两个入口。
class HarnessRuntime:
    # 把已经装好的环境与管理器放在一起。
    def __init__(self, context: Context, manager: PluginManager) -> None:
        # 接口从环境里查找具体能力。
        self.context = context
        # 卸载时需要管理器知道当初的安装顺序。
        self.manager = manager

    # 调用者只需提供服务名。
    def service(self, key: str) -> Any:
        # 由环境按当前层、父层的顺序寻找实现。
        return self.context.get(key)

    # 需要停止整套演示服务时从此处开始。
    def dispose(self) -> None:
        # 让插件管理器倒序撤销各项注册。
        self.manager.dispose()


# 从这里查看整套 Demo 究竟安装了哪些插件。
def build_runtime() -> HarnessRuntime:
    # 先准备没有业务服务的根环境。
    context = Context()
    # 由管理器根据依赖选择安装顺序。
    manager = PluginManager(context)

    # 故意把依赖多的驱动器列在前面，观察实际安装顺序为何不同。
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
    # 装配完成才把服务交给接口使用。
    return HarnessRuntime(context, manager)


# 同一进程只需装好一次，后续请求可以接着使用原队列和许可表。
@lru_cache(maxsize=1)
# 所有 HTTP 入口都通过这里取得运行环境。
def get_runtime() -> HarnessRuntime:
    # 首次调用才会执行上面的插件安装流程。
    return build_runtime()
