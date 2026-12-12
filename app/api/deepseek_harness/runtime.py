# 组装插件、模拟模型和 Agent Loop，在工具审批中断后继续。
"""Plugin composition, a minimal AgentLoop and a deterministic model adapter."""

# 从 `functools` 导入 `lru_cache`。
from functools import lru_cache
# 从 `pathlib` 导入 `Path`。
from pathlib import Path
# 从 `time` 导入 `perf_counter`。
from time import perf_counter
# 从 `typing` 导入 `Any`。
from typing import Any
# 从 `uuid` 导入 `uuid4`。
from uuid import uuid4

# 从 `.context` 导入 `Context`、`PluginContext`、`PluginManager`。
from .context import Context, PluginContext, PluginManager
# 从 `.session` 导入 `Session`、`SessionStore`。
from .session import Session, SessionStore
# 从 `.tools` 导入 `OneShotApproval`、`ToolDefinition`、`ToolRegistry`、`ToolRuntime`。
from .tools import OneShotApproval, ToolDefinition, ToolRegistry, ToolRuntime

# 将`Path(__file__).resolve().parents[3]`保存到 `PROJECT_ROOT`。
PROJECT_ROOT = Path(__file__).resolve().parents[3]
# 将`PROJECT_ROOT / '.tmp' / 'deepseek-harness-demo'`保存到 `DATA_ROOT`。
DATA_ROOT = PROJECT_ROOT / ".tmp" / "deepseek-harness-demo"
# 将`DATA_ROOT / 'reports'`保存到 `REPORT_ROOT`。
REPORT_ROOT = DATA_ROOT / "reports"


# 声明 `FakeLLM`，把相关状态和操作放在一起。
class FakeLLM:
    # 文档字符串，说明当前类或函数的职责。
    """Deterministic adapter: makes the runtime flow observable without an API key."""

    # 定义异步函数 `complete`。
    async def complete(
        # 声明参数`self`及其预期类型。
        self, messages: list[dict[str, Any]], tool_schemas: list[dict[str, Any]]
    # 从`dict`取构造有序元组。
    ) -> dict[str, Any]:
        # 将遍历来源并按表达式提取所需数据保存到 `tool_results`。
        tool_results = {
            # 从消息取名称。
            message["name"]: message
            # 为前面的推导表达式逐项提供输入。
            for message in messages
            # 仅保留符合此条件的元素。
            if message["role"] == "tool"
        # 结束当前参数列表或数据容器，回到外层表达式。
        }

        # 只有满足 `'read_sales_data' not in tool_results` 才进入此分支。
        if "read_sales_data" not in tool_results:
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置正文：文本 ``。
                "content": "",
                # 在当前字典中设置工具工具调用列表：构造列表。
                "tool_calls": [{
                    # 在当前字典中设置标识：生成随机标识的`hex`。
                    "id": uuid4().hex,
                    # 在当前字典中设置名称：文本 `read_sales_data`。
                    "name": "read_sales_data",
                    # 在当前字典中设置工具参数：按下列键值组装字典。
                    "args": {},
                # 结束当前参数列表或数据容器，回到外层表达式。
                }],
            # 结束当前参数列表或数据容器，回到外层表达式。
            }

        # 只有满足 `'write_report' not in tool_results` 才进入此分支。
        if "write_report" not in tool_results:
            # 将从从`tool_results`取`read_sales_data`取正文保存到 `sales`。
            sales = tool_results["read_sales_data"]["content"]
            # 将将变量插入模板生成文本保存到 `report`。
            report = (
                # 将变量插入模板生成文本。
                "# 本周销售分析\n\n"
                # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                "## 证据\n"
                # `{sales}`。
                f"{sales}\n\n"
                # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                "## 建议\n"
                # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                "优先检查重点商品的流量、转化率和库存情况，再决定是否调整价格。\n"
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置正文：文本 ``。
                "content": "",
                # 在当前字典中设置工具工具调用列表：构造列表。
                "tool_calls": [{
                    # 在当前字典中设置标识：生成随机标识的`hex`。
                    "id": uuid4().hex,
                    # 在当前字典中设置名称：文本 `write_report`。
                    "name": "write_report",
                    # 在当前字典中设置工具参数：按下列键值组装字典。
                    "args": {"content": report},
                # 结束当前参数列表或数据容器，回到外层表达式。
                }],
            # 结束当前参数列表或数据容器，回到外层表达式。
            }

        # 将从`tool_results`取写入报告保存到 `write_result`。
        write_result = tool_results["write_report"]
        # 只有满足 `write_result['is_error']` 才进入此分支。
        if write_result["is_error"]:
            # 向调用方返回按下列键值组装字典。
            return {
                # 在当前字典中设置正文：`'销售分析已经完成，但报告写入未执行。原因：' + write_result['content']`。
                "content": "销售分析已经完成，但报告写入未执行。原因：" + write_result["content"],
                # 在当前字典中设置工具工具调用列表：构造列表。
                "tool_calls": [],
            # 结束当前参数列表或数据容器，回到外层表达式。
            }

        # 向调用方返回按下列键值组装字典。
        return {
            # 在当前字典中设置正文：`'销售分析已经完成，报告已写入本地学习目录。' + write_result['content']`。
            "content": "销售分析已经完成，报告已写入本地学习目录。" + write_result["content"],
            # 在当前字典中设置工具工具调用列表：构造列表。
            "tool_calls": [],
        # 结束当前参数列表或数据容器，回到外层表达式。
        }


# 声明 `AgentLoop`，把相关状态和操作放在一起。
class AgentLoop:
    # 文档字符串，说明当前类或函数的职责。
    """The driver owns the model -> tool -> model execution cycle."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数`llm`及其预期类型。
        llm: FakeLLM,
        # 声明参数工具列表及其预期类型。
        tools: ToolRegistry,
        # 声明参数`tool_runtime`及其预期类型。
        tool_runtime: ToolRuntime,
        # 声明参数事件列表及其预期类型。
        events: Any,
        # 声明参数`max_steps`及其预期类型。
        max_steps: int = 8,
    # 空值 `None`。
    ) -> None:
        # 将`llm`保存到 `self.llm`。
        self.llm = llm
        # 将工具列表保存到 `self.tools`。
        self.tools = tools
        # 将`tool_runtime`保存到 `self.tool_runtime`。
        self.tool_runtime = tool_runtime
        # 将事件列表保存到 `self.events`。
        self.events = events
        # 将`max_steps`保存到 `self.max_steps`。
        self.max_steps = max_steps

    # 定义函数 `_snapshot`。
    def _snapshot(self, session: Session, status: str) -> dict[str, Any]:
        # 将遍历来源并按表达式提取所需数据保存到 `assistant_messages`。
        assistant_messages = [
            # 消息。
            message for message in session.derive_messages()
            # 仅保留符合此条件的元素。
            if message["role"] == "assistant" and message["content"]
        # 结束当前参数列表或数据容器，回到外层表达式。
        ]
        # 从事件历史找出仍待处理的工具调用，恢复时据此继续执行。
        pending = session.pending_tool_calls()
        # 向调用方返回按下列键值组装字典。
        return {
            # 在当前字典中设置会话标识：会话的会话标识。
            "session_id": session.session_id,
            # 在当前字典中设置执行状态：执行状态。
            "status": status,
            # 在当前字典中设置最终回答：`assistant_messages[-1]['content'] if assistant_messages else ''`。
            "reply": assistant_messages[-1]["content"] if assistant_messages else "",
            # 在当前字典中设置待处理项审批：`pending[0] if status == 'waiting_approval' and pending else None`。
            "pending_approval": pending[0] if status == "waiting_approval" and pending else None,
            # 在当前字典中设置消息列表：调用 `derive_messages`。
            "messages": session.derive_messages(),
            # 在当前字典中设置事件列表：会话的事件列表。
            "events": session.events,
        # 结束当前参数列表或数据容器，回到外层表达式。
        }

    # 定义异步函数 `run`。
    async def run(self, session: Session) -> dict[str, Any]:
        # 把事件交给已注册的监听器。
        self.events.emit("agent/turn-start", {"session_id": session.session_id})

        # 遍历 `range(1, self.max_steps + 1)`，当前元素赋给 `step`。
        for step in range(1, self.max_steps + 1):
            # 把元素追加到列表或事件日志。
            session.append("step/start", {"step": step})
            # 把事件交给已注册的监听器。
            self.events.emit(
                # 文本 `agent/step-start`。
                "agent/step-start",
                # 在当前字典中设置会话标识：会话的会话标识。
                {"session_id": session.session_id, "step": step},
            # 结束当前参数列表或数据容器，回到外层表达式。
            )

            # 从事件历史找出仍待处理的工具调用，恢复时据此继续执行。
            pending = session.pending_tool_calls()
            # 只有没有未完成工具调用时才请求模型产生下一步。
            if not pending:
                # 将等待异步结果：调用 `complete`保存到 `response`。
                response = await self.llm.complete(
                    # 调用 `derive_messages`。
                    session.derive_messages(),
                    # 调用 `schemas`。
                    self.tools.schemas(),
                # 结束当前参数列表或数据容器，回到外层表达式。
                )
                # 将从响应读取工具工具调用列表保存到 `tool_calls`。
                tool_calls = response.get("tool_calls", [])
                # 只有满足 `tool_calls` 才进入此分支。
                if tool_calls:
                    # 把元素追加到列表或事件日志。
                    session.append(
                        # 文本 `assistant/message`。
                        "assistant/message",
                        # 在当前字典中设置正文：从响应读取正文。
                        {"content": response.get("content", ""), "tool_calls": tool_calls},
                    # 结束当前参数列表或数据容器，回到外层表达式。
                    )
                    # 遍历 `tool_calls`，当前元素赋给 `call`。
                    for call in tool_calls:
                        # 把元素追加到列表或事件日志。
                        session.append("tool/call", call)
                    # 从事件历史找出仍待处理的工具调用，恢复时据此继续执行。
                    pending = session.pending_tool_calls()
                # 前面的条件不成立时执行此分支。
                else:
                    # 把元素追加到列表或事件日志。
                    session.append(
                        # 文本 `assistant/message`。
                        "assistant/message",
                        # 在当前字典中设置正文：从响应读取正文。
                        {"content": response.get("content", ""), "tool_calls": []},
                    # 结束当前参数列表或数据容器，回到外层表达式。
                    )
                    # 把元素追加到列表或事件日志。
                    session.append("step/end", {"step": step})
                    # 把元素追加到列表或事件日志。
                    session.append("turn/end", {"status": "completed"})
                    # 把事件交给已注册的监听器。
                    self.events.emit(
                        # 文本 `agent/turn-end`。
                        "agent/turn-end",
                        # 在当前字典中设置会话标识：会话的会话标识。
                        {"session_id": session.session_id, "status": "completed"},
                    # 结束当前参数列表或数据容器，回到外层表达式。
                    )
                    # 向调用方返回调用 `_snapshot`。
                    return self._snapshot(session, "completed")

            # 逐个处理仍未完成的工具调用，并写回结果或审批中断。
            for call in pending:
                # 将等待异步结果：执行指定的数据库语句或工具逻辑保存到 `outcome`。
                outcome = await self.tool_runtime.execute(call)
                # 只有满足 `outcome['status'] == 'approval_required'` 才进入此分支。
                if outcome["status"] == "approval_required":
                    # 把元素追加到列表或事件日志。
                    session.append("approval/requested", {
                        # 在当前字典中设置工具调用标识：从工具调用取标识。
                        "tool_call_id": call["id"],
                        # 在当前字典中设置名称：从工具调用取名称。
                        "name": call["name"],
                        # 在当前字典中设置原因：从执行结果取正文。
                        "reason": outcome["content"],
                    # 结束当前参数列表或数据容器，回到外层表达式。
                    })
                    # 把元素追加到列表或事件日志。
                    session.append("step/paused", {"step": step})
                    # 向调用方返回调用 `_snapshot`。
                    return self._snapshot(session, "waiting_approval")

                # 将工具结果追加到会话事件日志，下一轮可据此重建模型消息。
                session.append("tool/result", outcome)
                # 把事件交给已注册的监听器。
                self.events.emit("agent/tool-result", outcome)

            # 把元素追加到列表或事件日志。
            session.append("step/end", {"step": step})

        # 把元素追加到列表或事件日志。
        session.append("turn/end", {"status": "max_steps"})
        # 向调用方返回调用 `_snapshot`。
        return self._snapshot(session, "max_steps")


# 声明 `AgentRegistry`，把相关状态和操作放在一起。
class AgentRegistry:
    # 文档字符串，说明当前类或函数的职责。
    """Public Agent-facing service; a driver plugin supplies the loop implementation."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数`sessions`及其预期类型。
        sessions: SessionStore,
        # 声明参数`approvals`及其预期类型。
        approvals: OneShotApproval,
        # 声明参数事件列表及其预期类型。
        events: Any,
    # 空值 `None`。
    ) -> None:
        # 将`sessions`保存到 `self.sessions`。
        self.sessions = sessions
        # 将`approvals`保存到 `self.approvals`。
        self.approvals = approvals
        # 将事件列表保存到 `self.events`。
        self.events = events
        # 声明`self._loop`的类型，初始值由空值 `None`给出。
        self._loop: AgentLoop | None = None

    # 定义函数 `register_loop`。
    def register_loop(self, loop: AgentLoop):
        # 只有满足 `self._loop is not None` 才进入此分支。
        if self._loop is not None:
            # 报告当前流程无法继续的原因。
            raise RuntimeError("AgentLoop driver 已经注册")

        # 将循环保存到 `self._loop`。
        self._loop = loop

        # 定义函数 `dispose`。
        def dispose() -> None:
            # 只有满足 `self._loop is loop` 才进入此分支。
            if self._loop is loop:
                # 将空值 `None`保存到 `self._loop`。
                self._loop = None

        # 向调用方返回`dispose`。
        return dispose

    # 定义函数 `_driver`。
    def _driver(self) -> AgentLoop:
        # 只有满足 `self._loop is None` 才进入此分支。
        if self._loop is None:
            # 报告当前流程无法继续的原因。
            raise RuntimeError("没有可用的 AgentLoop driver")
        # 向调用方返回`self`的`_loop`。
        return self._loop

    # 定义异步函数 `run`。
    async def run(self, query: str) -> dict[str, Any]:
        # 将调用 `create`保存到 `session`。
        session = self.sessions.create()
        # 把元素追加到列表或事件日志。
        session.append("turn/start", {"source": "user"})
        # 把元素追加到列表或事件日志。
        session.append("user/message", {"content": query})
        # 把事件交给已注册的监听器。
        self.events.emit("agent/created", {"session_id": session.session_id})
        # 向调用方返回等待异步结果：调用 `run`。
        return await self._driver().run(session)

    # 定义异步函数 `approve`。
    async def approve(self, session_id: str, approve: bool) -> dict[str, Any]:
        # 将打开文件，由上下文管理器负责关闭保存到 `session`。
        session = self.sessions.open(session_id)
        # 从事件历史找出仍待处理的工具调用，恢复时据此继续执行。
        pending = session.pending_tool_calls()
        # 只有没有未完成工具调用时才请求模型产生下一步。
        if not pending:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError("当前 Session 没有等待审批的工具调用")

        # 将`pending[0]`保存到 `call`。
        call = pending[0]
        # 把元素追加到列表或事件日志。
        session.append("approval/decided", {
            # 在当前字典中设置工具调用标识：从工具调用取标识。
            "tool_call_id": call["id"],
            # 在当前字典中设置`decision`：`'approve' if approve else 'reject'`。
            "decision": "approve" if approve else "reject",
        # 结束当前参数列表或数据容器，回到外层表达式。
        })

        # 只有满足 `approve` 才进入此分支。
        if approve:
            # 调用 `grant`。
            self.approvals.grant(call["id"])
        # 前面的条件不成立时执行此分支。
        else:
            # 把元素追加到列表或事件日志。
            session.append("tool/result", {
                # 在当前字典中设置工具调用标识：从工具调用取标识。
                "tool_call_id": call["id"],
                # 在当前字典中设置名称：从工具调用取名称。
                "name": call["name"],
                # 在当前字典中设置正文：文本 `用户拒绝了这次写操作。`。
                "content": "用户拒绝了这次写操作。",
                # 在当前字典中设置执行状态：文本 `rejected`。
                "status": "rejected",
                # 在当前字典中设置`is_error`：`True`。
                "is_error": True,
            # 结束当前参数列表或数据容器，回到外层表达式。
            })

        # 向调用方返回等待异步结果：调用 `run`。
        return await self._driver().run(session)

    # 定义函数 `inspect`。
    def inspect(self, session_id: str) -> dict[str, Any]:
        # 向调用方返回调用 `to_dict`。
        return self.sessions.open(session_id).to_dict()


# 声明 `SessionPlugin`，把相关状态和操作放在一起。
class SessionPlugin:
    # 将文本 `session-jsonl`保存到 `name`。
    name = "session-jsonl"
    # 声明`requires`的类型，初始值由构造有序元组给出。
    requires: tuple[str, ...] = ()

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 将服务公开给依赖它的插件。
        ctx.provide("sessions", SessionStore(DATA_ROOT / "sessions"))


# 声明 `ModelPlugin`，把相关状态和操作放在一起。
class ModelPlugin:
    # 将文本 `fake-llm-provider`保存到 `name`。
    name = "fake-llm-provider"
    # 声明`requires`的类型，初始值由构造有序元组给出。
    requires: tuple[str, ...] = ()

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 将服务公开给依赖它的插件。
        ctx.provide("llm", FakeLLM())


# 声明 `ToolsPlugin`，把相关状态和操作放在一起。
class ToolsPlugin:
    # 将文本 `tool-registry`保存到 `name`。
    name = "tool-registry"
    # 声明`requires`的类型，初始值由构造有序元组给出。
    requires: tuple[str, ...] = ()

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 定义函数 `read_sales_data`。
        def read_sales_data(_: dict[str, Any]) -> str:
            # 向调用方返回本行定义的文本。
            return (
                # 本行定义的文本。
                "本周销售额 9.2 万元，环比下降 18%；商品 A 销量下降 25%，"
                # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                "商品 B 出现库存不足。以上均为 Demo 模拟数据。"
            # 结束当前参数列表或数据容器，回到外层表达式。
            )

        # 定义函数 `write_report`。
        def write_report(args: dict[str, Any]) -> str:
            # 按需创建目录。
            REPORT_ROOT.mkdir(parents=True, exist_ok=True)
            # 将`REPORT_ROOT / f'{uuid4().hex}.md'`保存到 `report_path`。
            report_path = REPORT_ROOT / f"{uuid4().hex}.md"
            # 按指定编码写入文本。
            report_path.write_text(args["content"], encoding="utf-8")
            # 将检查路径相对位置或计算相对路径保存到 `relative_path`。
            relative_path = report_path.relative_to(PROJECT_ROOT)
            # 向调用方返回将变量插入模板生成文本。
            return f"报告路径：{relative_path}"

        # 将调用 `ToolRegistry`保存到 `registry`。
        registry = ToolRegistry()
        # 将定义登记到注册表。
        registry.register(ToolDefinition(
            # 传入名称：文本 `read_sales_data`。
            name="read_sales_data",
            # 传入供文档或模型阅读的说明：文本 `读取本 Demo 内置的模拟销售数据。`。
            description="读取本 Demo 内置的模拟销售数据。",
            # 传入已记录的工具副作用：文本 `read`。
            effect="read",
            # 传入事件处理器：`read_sales_data`。
            handler=read_sales_data,
            # 传入`parameters`：按下列键值组装字典。
            parameters={"type": "object", "properties": {}},
        # 结束当前参数列表或数据容器，回到外层表达式。
        ))
        # 将定义登记到注册表。
        registry.register(ToolDefinition(
            # 传入名称：文本 `write_report`。
            name="write_report",
            # 传入供文档或模型阅读的说明：文本 `把分析报告写入本地学习目录；这是写操作，需要审批。`。
            description="把分析报告写入本地学习目录；这是写操作，需要审批。",
            # 传入已记录的工具副作用：文本 `write`。
            effect="write",
            # 传入事件处理器：写入报告。
            handler=write_report,
            # 传入`parameters`：按下列键值组装字典。
            parameters={
                # 在当前字典中设置`type`：文本 `object`。
                "type": "object",
                # 在当前字典中设置`properties`：按下列键值组装字典。
                "properties": {"content": {"type": "string"}},
                # 在当前字典中设置`required`：构造列表。
                "required": ["content"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            },
        # 结束当前参数列表或数据容器，回到外层表达式。
        ))
        # 将服务公开给依赖它的插件。
        ctx.provide("tools", registry)
        # 将服务公开给依赖它的插件。
        ctx.provide("tool_runtime", ToolRuntime(registry, ctx.events))


# 声明 `ApprovalPlugin`，把相关状态和操作放在一起。
class ApprovalPlugin:
    # 将文本 `one-shot-approval`保存到 `name`。
    name = "one-shot-approval"
    # 将构造有序元组保存到 `requires`。
    requires = ("tool_runtime", "tools")

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 将调用 `OneShotApproval`保存到 `approvals`。
        approvals = OneShotApproval()
        # 将服务公开给依赖它的插件。
        ctx.provide("approval", approvals)

        # 定义异步函数 `approval_gate`。
        async def approval_gate(decision: dict[str, Any], next_: Any) -> Any:
            # 将从`decision`取`definition`保存到 `definition`。
            definition = decision["definition"]
            # 将从`decision`取工具调用保存到 `call`。
            call = decision["call"]
            # 只有满足 `definition.effect == 'write' and (not approvals.consume(call['id']))` 才进入此分支。
            if definition.effect == "write" and not approvals.consume(call["id"]):
                # 向调用方返回按下列键值组装字典。
                return {
                    # `decision`。
                    **decision,
                    # 在当前字典中设置`allowed`：`False`。
                    "allowed": False,
                    # 在当前字典中设置`needs_approval`：`True`。
                    "needs_approval": True,
                    # 在当前字典中设置原因：文本 `该工具会产生写入副作用，需要对这一次调用单独审批。`。
                    "reason": "该工具会产生写入副作用，需要对这一次调用单独审批。",
                # 结束当前参数列表或数据容器，回到外层表达式。
                }
            # 向调用方返回等待异步结果：调用 `next_`。
            return await next_(decision)

        # 调用 `on_waterfall`。
        ctx.on_waterfall("tools/pre-execute", approval_gate)


# 声明 `ToolMetricsPlugin`，把相关状态和操作放在一起。
class ToolMetricsPlugin:
    # 将文本 `tool-metrics`保存到 `name`。
    name = "tool-metrics"
    # 将构造有序元组保存到 `requires`。
    requires = ("tool_runtime",)

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 声明`metrics`的类型，初始值由构造列表给出。
        metrics: list[dict[str, Any]] = []

        # 定义异步函数 `measure`。
        async def measure(payload: dict[str, Any], next_: Any) -> Any:
            # 将调用 `perf_counter`保存到 `started`。
            started = perf_counter()
            # 将等待异步结果：调用 `next_`保存到 `outcome`。
            outcome = await next_(payload)
            # 将调用 `round`保存到 `duration_ms`。
            duration_ms = round((perf_counter() - started) * 1000, 2)
            # 将`duration_ms`保存到 `outcome['duration_ms']`。
            outcome["duration_ms"] = duration_ms
            # 把元素追加到列表或事件日志。
            metrics.append({
                # 在当前字典中设置工具：从事件载荷取`definition`的名称。
                "tool": payload["definition"].name,
                # 在当前字典中设置`duration_ms`：`duration_ms`。
                "duration_ms": duration_ms,
                # 在当前字典中设置执行状态：从执行结果取执行状态。
                "status": outcome["status"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 向调用方返回执行结果。
            return outcome

        # 调用 `on_waterfall`。
        ctx.on_waterfall("tools/execute", measure)
        # 将服务公开给依赖它的插件。
        ctx.provide("tool_metrics", metrics)


# 声明 `AgentApiPlugin`，把相关状态和操作放在一起。
class AgentApiPlugin:
    # 文档字符串，说明当前类或函数的职责。
    """Provides the public Agent Registry, without choosing a driver."""

    # 将文本 `agent-api`保存到 `name`。
    name = "agent-api"
    # 将构造有序元组保存到 `requires`。
    requires = ("sessions", "approval")

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 将调用 `AgentRegistry`保存到 `agents`。
        agents = AgentRegistry(
            # 传入`sessions`：获取插件运行所需的已注册服务。
            sessions=ctx.require("sessions"),
            # 传入`approvals`：获取插件运行所需的已注册服务。
            approvals=ctx.require("approval"),
            # 传入事件列表：`ctx`的事件列表。
            events=ctx.events,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
        # 将服务公开给依赖它的插件。
        ctx.provide("agents", agents)


# 声明 `AgentLoopPlugin`，把相关状态和操作放在一起。
class AgentLoopPlugin:
    # 文档字符串，说明当前类或函数的职责。
    """Provides the default loop implementation to the Agent Registry."""

    # 将文本 `agent-loop-driver`保存到 `name`。
    name = "agent-loop-driver"
    # 将构造有序元组保存到 `requires`。
    requires = ("agents", "llm", "tools", "tool_runtime")

    # 定义函数 `apply`。
    def apply(self, ctx: PluginContext) -> None:
        # 将调用 `AgentLoop`保存到 `loop`。
        loop = AgentLoop(
            # 传入`llm`：获取插件运行所需的已注册服务。
            llm=ctx.require("llm"),
            # 传入工具列表：获取插件运行所需的已注册服务。
            tools=ctx.require("tools"),
            # 传入`tool_runtime`：获取插件运行所需的已注册服务。
            tool_runtime=ctx.require("tool_runtime"),
            # 传入事件列表：`ctx`的事件列表。
            events=ctx.events,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
        # 声明`agents`的类型，初始值由获取插件运行所需的已注册服务给出。
        agents: AgentRegistry = ctx.require("agents")
        # 调用 `effect`。
        ctx.effect(agents.register_loop(loop))


# 声明 `HarnessRuntime`，把相关状态和操作放在一起。
class HarnessRuntime:
    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, context: Context, manager: PluginManager) -> None:
        # 将上下文保存到 `self.context`。
        self.context = context
        # 将`manager`保存到 `self.manager`。
        self.manager = manager

    # 定义函数 `service`。
    def service(self, key: str) -> Any:
        # 只有满足 `key not in self.context.services` 才进入此分支。
        if key not in self.context.services:
            # 报告当前流程无法继续的原因。
            raise RuntimeError(f"Harness 服务不存在：{key}")
        # 向调用方返回从`self`的上下文的`services`取键。
        return self.context.services[key]

    # 定义函数 `dispose`。
    def dispose(self) -> None:
        # 调用 `dispose`。
        self.manager.dispose()


# 定义函数 `build_runtime`。
def build_runtime() -> HarnessRuntime:
    # 将调用 `Context`保存到 `context`。
    context = Context()
    # 将调用 `PluginManager`保存到 `manager`。
    manager = PluginManager(context)

    # Deliberately shuffled: PluginManager resolves dependencies from services.
    # 按服务依赖装配插件。
    manager.mount([
        # 调用 `AgentLoopPlugin`。
        AgentLoopPlugin(),
        # 调用 `AgentApiPlugin`。
        AgentApiPlugin(),
        # 调用 `ApprovalPlugin`。
        ApprovalPlugin(),
        # 调用 `ToolMetricsPlugin`。
        ToolMetricsPlugin(),
        # 调用 `ToolsPlugin`。
        ToolsPlugin(),
        # 调用 `ModelPlugin`。
        ModelPlugin(),
        # 调用 `SessionPlugin`。
        SessionPlugin(),
    # 结束当前参数列表或数据容器，回到外层表达式。
    ])
    # 向调用方返回调用 `HarnessRuntime`。
    return HarnessRuntime(context, manager)


# 缓存装配后的对象，后续请求可以复用此实例。
@lru_cache(maxsize=1)
# 定义函数 `get_runtime`。
def get_runtime() -> HarnessRuntime:
    # 向调用方返回调用 `build_runtime`。
    return build_runtime()
