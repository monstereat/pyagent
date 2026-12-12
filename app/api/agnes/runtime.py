# 用阶段索引推进证据收集、模型起草、审批与发布。
"""Pluggable Loop + Host/Core boundary inspired by Agnes Harness."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 导入 `json`，供本模块调用。
import json
# 导入 `uuid`，供本模块调用。
import uuid
# 从 `dataclasses` 导入 `dataclass`。
from dataclasses import dataclass
# 从 `typing` 导入 `Any`、`Callable`。
from typing import Any, Callable

# 从 `langchain_core.messages` 导入 `HumanMessage`、`SystemMessage`。
from langchain_core.messages import HumanMessage, SystemMessage

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model
# 从 `.store` 导入 `RunStore`。
from .store import RunStore
# 从 `.tools` 导入 `ToolRegistry`、`ToolRuntime`、`register_demo_tools`。
from .tools import ToolRegistry, ToolRuntime, register_demo_tools

# 将文本 `agnes.workflow-demo`保存到 `LOOP_ID`。
LOOP_ID = "agnes.workflow-demo"
# 将文本 `0.1.0`保存到 `LOOP_VERSION`。
LOOP_VERSION = "0.1.0"


# 根据字段声明生成构造方法等基础方法。
@dataclass
# 声明 `LoopContext`，把相关状态和操作放在一起。
class LoopContext:
    # 文档字符串，说明当前类或函数的职责。
    """Narrow ports supplied by Core; a Loop does not own persistence or tool permissions."""

    # 声明运行标识的类型。
    run_id: str
    # 声明模型的类型。
    model: Any
    # 声明`_store`的类型。
    _store: RunStore
    # 声明工具列表的类型。
    tools: ToolRuntime

    # 定义函数 `emit`，把事件交给已注册的监听器。
    def emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        # 调用 `record_event`。
        self._store.record_event(self.run_id, event_type, payload)

    # 定义函数 `checkpoint`，保存当前运行状态与阶段事件。
    def checkpoint(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数运行状态及其预期类型。
        state: dict[str, Any],
        # 声明参数执行状态及其预期类型。
        status: str,
        # 声明参数`event_type`及其预期类型。
        event_type: str,
        # 声明参数事件载荷及其预期类型。
        payload: dict[str, Any] | None = None,
    # 空值 `None`。
    ) -> None:
        # 写入恢复时需要的执行状态。
        self._store.save_checkpoint(self.run_id, state, status, event_type, payload)

    # 定义函数 `execute_tool`。
    def execute_tool(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数工具执行标识及其预期类型。
        invocation_id: str,
        # 声明参数名称及其预期类型。
        name: str,
        # 声明参数工具参数及其预期类型。
        args: dict[str, Any],
    # 从`dict`取构造有序元组。
    ) -> dict[str, Any]:
        # 向调用方返回执行指定的数据库语句或工具逻辑。
        return self.tools.execute(self.run_id, invocation_id, name, args)


# 声明 `AgnesWorkflowLoop`，把相关状态和操作放在一起。
class AgnesWorkflowLoop:
    # 文档字符串，说明当前类或函数的职责。
    """A deterministic business workflow: collect evidence -> draft -> approved publish."""

    # 定义异步函数 `step`。
    async def step(self, ctx: LoopContext, state: dict[str, Any]) -> str:
        # 将从运行状态取索引保存到 `index`。
        index = state["index"]
        # 将从运行状态取数据保存到 `data`。
        data = state["data"]

        # 阶段 0 收集证据，成功后才把运行进度推进到模型起草。
        if index == 0:
            # 把事件交给已注册的监听器。
            ctx.emit("stage_started", {"stage": "collect_evidence"})
            # 将调用 `execute_tool`保存到 `result`。
            result = ctx.execute_tool(
                # 传入工具执行标识：将变量插入模板生成文本。
                invocation_id=f'{ctx.run_id}:lookup:v1',
                # 传入名称：文本 `lookup_business_context`。
                name="lookup_business_context",
                # 传入工具参数：按下列键值组装字典。
                args={"query": state["query"]},
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 只有满足 `result['status'] != 'completed'` 才进入此分支。
            if result["status"] != "completed":
                # 报告当前流程无法继续的原因。
                raise RuntimeError(f"读取模拟业务数据失败：{result}")
            # 将从结果取结果保存到 `data['evidence']`。
            data["evidence"] = result["result"]
            # 将`1`保存到 `state['index']`。
            state["index"] = 1
            # 保存当前运行状态与阶段事件。
            ctx.checkpoint(state, "running", "stage_completed", {
                # 在当前字典中设置业务阶段：文本 `collect_evidence`。
                "stage": "collect_evidence",
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 向调用方返回文本 `running`。
            return "running"

        # 阶段 1 将证据交给模型生成可供人工审核的草稿。
        if index == 1:
            # 把事件交给已注册的监听器。
            ctx.emit("stage_started", {"stage": "draft_analysis"})
            # 将把 Python 数据编码为 JSON 文本保存到 `evidence`。
            evidence = json.dumps(data["evidence"], ensure_ascii=False)
            # 将等待异步结果：等待模型或异步工具完成调用保存到 `response`。
            response = await ctx.model.ainvoke([
                # 传入正文：本行定义的文本。
                SystemMessage(content=(
                    # 本行定义的文本。
                    "你是企业业务分析师。只依据给定的模拟证据分析，不要编造数据。"
                    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                    "区分已知事实、可能原因和待验证假设。用简洁中文输出：结论、证据、原因判断、"
                    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                    "建议动作、风险与待验证事项。不要执行任何真实业务操作。"
                # 结束当前参数列表或数据容器，回到外层表达式。
                )),
                # 传入正文：将变量插入模板生成文本。
                HumanMessage(content=(
                    # 将变量插入模板生成文本。
                    f"用户问题：{state['query']}\n"
                    # `{evidence}`。
                    f"模拟证据：{evidence}\n"
                    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                    "请生成一份可供人工审核的分析报告。"
                # 结束当前参数列表或数据容器，回到外层表达式。
                )),
            # 结束当前参数列表或数据容器，回到外层表达式。
            ])
            # 将响应的正文保存到 `content`。
            content = response.content
            # 只有满足 `isinstance(content, list)` 才进入此分支。
            if isinstance(content, list):
                # 将用指定分隔符连接文本保存到 `draft`。
                draft = "\n".join(
                    # 转换为字符串。
                    str(item.get("text", ""))
                    # 为前面的推导表达式逐项提供输入。
                    for item in content
                    # 仅保留符合此条件的元素。
                    if isinstance(item, dict) and item.get("type") == "text"
                # 结束当前参数列表或数据容器，回到外层表达式。
                )
            # 前面的条件不成立时执行此分支。
            else:
                # 将转换为字符串保存到 `draft`。
                draft = str(content)
            # 只有满足 `not draft.strip()` 才进入此分支。
            if not draft.strip():
                # 报告当前流程无法继续的原因。
                raise RuntimeError("模型没有生成报告内容")
            # 将从报告草稿取`:20000`保存到 `data['draft']`。
            data["draft"] = draft[:20000]
            # 将`2`保存到 `state['index']`。
            state["index"] = 2
            # 保存当前运行状态与阶段事件。
            ctx.checkpoint(state, "running", "stage_completed", {
                # 在当前字典中设置业务阶段：文本 `draft_analysis`。
                "stage": "draft_analysis",
                # 在当前字典中设置草稿字符数：计算元素或字符数量。
                "draft_characters": len(data["draft"]),
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 向调用方返回文本 `running`。
            return "running"

        # 阶段 2 准备或恢复发布调用，审批结果决定是否继续。
        if index == 2:
            # 将从运行状态读取待处理项工具工具调用保存到 `pending`。
            pending = state.get("pending_tool_call")
            # 首次进入发布阶段时生成待执行调用，恢复时沿用已保存的原调用。
            if pending is None:
                # 将按下列键值组装字典保存到 `pending`。
                pending = {
                    # 在当前字典中设置工具执行标识：将变量插入模板生成文本。
                    "invocation_id": f"{ctx.run_id}:publish:v1",
                    # 在当前字典中设置名称：文本 `publish_report`。
                    "name": "publish_report",
                    # 在当前字典中设置工具参数：按下列键值组装字典。
                    "args": {"content": data["draft"]},
                # 结束当前参数列表或数据容器，回到外层表达式。
                }
                # 将待处理项保存到 `state['pending_tool_call']`。
                state["pending_tool_call"] = pending
                # Persist the exact invocation before asking for approval or dispatching it.
                # 保存当前运行状态与阶段事件。
                ctx.checkpoint(state, "running", "tool_call_prepared", {
                    # 在当前字典中设置工具执行标识：从待处理项取工具执行标识。
                    "invocation_id": pending["invocation_id"],
                    # 在当前字典中设置工具：从待处理项取名称。
                    "tool": pending["name"],
                # 结束当前参数列表或数据容器，回到外层表达式。
                })

            # 将调用 `execute_tool`保存到 `result`。
            result = ctx.execute_tool(
                # 传入工具执行标识：从待处理项取工具执行标识。
                invocation_id=pending["invocation_id"],
                # 传入名称：从待处理项取名称。
                name=pending["name"],
                # 传入工具参数：从待处理项取工具参数。
                args=pending["args"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            )
            # 工具尚未获批，将流程停在当前阶段以便稍后恢复。
            if result["status"] == "approval_required":
                # 将文本 `waiting_approval`保存到 `state['status']`。
                state["status"] = "waiting_approval"
                # 保存当前运行状态与阶段事件。
                ctx.checkpoint(state, "waiting_approval", "run_parked", {
                    # 在当前字典中设置工具执行标识：从待处理项取工具执行标识。
                    "invocation_id": pending["invocation_id"],
                    # 在当前字典中设置工具：从待处理项取名称。
                    "tool": pending["name"],
                    # 在当前字典中设置原因：文本 `human_approval_required`。
                    "reason": "human_approval_required",
                # 结束当前参数列表或数据容器，回到外层表达式。
                })
                # 向调用方返回文本 `parked`。
                return "parked"
            # 只有满足 `result['status'] == 'rejected'` 才进入此分支。
            if result["status"] == "rejected":
                # 将文本 `cancelled`保存到 `state['status']`。
                state["status"] = "cancelled"
                # 清除不再等待执行的工具调用，避免后续阶段重新处理。
                state["pending_tool_call"] = None
                # 保存当前运行状态与阶段事件。
                ctx.checkpoint(state, "cancelled", "run_cancelled", {
                    # 在当前字典中设置原因：文本 `tool_approval_rejected`。
                    "reason": "tool_approval_rejected",
                # 结束当前参数列表或数据容器，回到外层表达式。
                })
                # 向调用方返回文本 `cancelled`。
                return "cancelled"
            # 只有满足 `result['status'] != 'completed'` 才进入此分支。
            if result["status"] != "completed":
                # 报告当前流程无法继续的原因。
                raise RuntimeError(f"报告发布未执行：{result}")

            # 将从结果取结果保存到 `data['published']`。
            data["published"] = result["result"]
            # 清除不再等待执行的工具调用，避免后续阶段重新处理。
            state["pending_tool_call"] = None
            # 将`3`保存到 `state['index']`。
            state["index"] = 3
            # 保存当前运行状态与阶段事件。
            ctx.checkpoint(state, "running", "stage_completed", {
                # 在当前字典中设置业务阶段：文本 `publish_report`。
                "stage": "publish_report",
                # 在当前字典中设置路径：从从结果取结果取路径。
                "path": result["result"]["path"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 向调用方返回文本 `running`。
            return "running"

        # 阶段 3 保存最终完成状态和报告产物。
        if index == 3:
            # 将文本 `completed`保存到 `state['status']`。
            state["status"] = "completed"
            # 保存当前运行状态与阶段事件。
            ctx.checkpoint(state, "completed", "run_completed", {
                # 在当前字典中设置报告：从数据读取`published`。
                "report": data.get("published"),
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 向调用方返回文本 `completed`。
            return "completed"

        # 报告当前流程无法继续的原因。
        raise RuntimeError(f"未知 Workflow 阶段：{index}")


# 将从`Callable`取构造有序元组保存到 `LoopFactory`。
LoopFactory = Callable[[], AgnesWorkflowLoop]


# 声明 `LoopRegistry`，把相关状态和操作放在一起。
class LoopRegistry:
    # 文档字符串，说明当前类或函数的职责。
    """Provider registry: Host selects a Loop by its pinned id and version."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self):
        # 声明`self._factories`的类型，初始值由按下列键值组装字典给出。
        self._factories: dict[tuple[str, str], LoopFactory] = {}

    # 定义函数 `register`，将定义登记到注册表。
    def register(self, loop_id: str, version: str, factory: LoopFactory) -> None:
        # 将构造有序元组保存到 `key`。
        key = (loop_id, version)
        # 只有满足 `key in self._factories` 才进入此分支。
        if key in self._factories:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError(f"Loop 重复注册：{loop_id}@{version}")
        # 将`factory`保存到 `self._factories[key]`。
        self._factories[key] = factory

    # 定义函数 `create`。
    def create(self, loop_id: str, version: str) -> AgnesWorkflowLoop:
        # 将按键读取字典值，缺少该键时使用默认值保存到 `factory`。
        factory = self._factories.get((loop_id, version))
        # 只有满足 `factory is None` 才进入此分支。
        if factory is None:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError(f"没有注册 Loop：{loop_id}@{version}")
        # 向调用方返回调用 `factory`。
        return factory()


# 声明 `AgnesDemoPlugin`，把相关状态和操作放在一起。
class AgnesDemoPlugin:
    # 文档字符串，说明当前类或函数的职责。
    """A tiny plugin that contributes one Loop and two tools to the Host."""

    # 定义函数 `install`。
    def install(self, host: AgnesHost) -> None:
        # 调用 `register_demo_tools`。
        register_demo_tools(host.tool_registry)
        # 将定义登记到注册表。
        host.loop_registry.register(LOOP_ID, LOOP_VERSION, AgnesWorkflowLoop)


# 声明 `AgnesCore`，把相关状态和操作放在一起。
class AgnesCore:
    # 文档字符串，说明当前类或函数的职责。
    """Core coordinator: checkpointing, event facts, tool runtime and resume authority."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数存储及其预期类型。
        store: RunStore,
        # 声明参数`loops`及其预期类型。
        loops: LoopRegistry,
        # 声明参数工具列表及其预期类型。
        tools: ToolRuntime,
        # 声明参数`model_factory`及其预期类型。
        model_factory: Callable[[], Any] = get_deepseek_model,
    # 结束当前参数列表或数据容器，回到外层表达式。
    ):
        # 将存储保存到 `self.store`。
        self.store = store
        # 将`loops`保存到 `self.loops`。
        self.loops = loops
        # 将工具列表保存到 `self.tools`。
        self.tools = tools
        # 将`model_factory`保存到 `self.model_factory`。
        self.model_factory = model_factory

    # 定义函数 `get_run`。
    def get_run(self, run_id: str) -> dict[str, Any]:
        # 将调用 `get_run`保存到 `record`。
        record = self.store.get_run(run_id)
        # 只有满足 `record is None` 才进入此分支。
        if record is None:
            # 调用 `KeyError`。
            raise KeyError(f"Run 不存在：{run_id}")
        # 向调用方返回按下列键值组装字典。
        return {**record, "events": self.store.get_events(run_id)}

    # 定义异步函数 `start`。
    async def start(self, query: str) -> dict[str, Any]:
        # 将调用 `model_factory`保存到 `model`。
        model = self.model_factory()
        # 将生成随机标识的`hex`保存到 `run_id`。
        run_id = uuid.uuid4().hex
        # 将按下列键值组装字典保存到 `state`。
        state = {
            # 在当前字典中设置循环：按下列键值组装字典。
            "loop": {"id": LOOP_ID, "version": LOOP_VERSION},
            # 在当前字典中设置用户问题：用户问题。
            "query": query,
            # 在当前字典中设置索引：`0`。
            "index": 0,
            # 在当前字典中设置数据：按下列键值组装字典。
            "data": {},
            # 在当前字典中设置待处理项工具工具调用：空值 `None`。
            "pending_tool_call": None,
            # 在当前字典中设置执行状态：文本 `running`。
            "status": "running",
        # 结束当前参数列表或数据容器，回到外层表达式。
        }
        # 调用 `create_run`。
        self.store.create_run(run_id, state)
        # 向调用方返回等待异步结果：调用 `advance`。
        return await self.advance(run_id, model=model)

    # 定义异步函数 `advance`。
    async def advance(self, run_id: str, model: Any | None = None) -> dict[str, Any]:
        # 将调用 `get_run`保存到 `record`。
        record = self.store.get_run(run_id)
        # 只有满足 `record is None` 才进入此分支。
        if record is None:
            # 调用 `KeyError`。
            raise KeyError(f"Run 不存在：{run_id}")
        # 将从`record`取运行状态保存到 `state`。
        state = record["state"]

        # 只有满足 `record['status'] in {'completed', 'cancelled'}` 才进入此分支。
        if record["status"] in {"completed", "cancelled"}:
            # 向调用方返回调用 `get_run`。
            return self.get_run(run_id)

        # 只有满足 `record['status'] == 'waiting_approval'` 才进入此分支。
        if record["status"] == "waiting_approval":
            # 将从运行状态读取待处理项工具工具调用保存到 `pending`。
            pending = state.get("pending_tool_call")
            # 将`self.store.get_decision(pending['invocation_id']) if pending else None`保存到 `verdict`。
            verdict = self.store.get_decision(pending["invocation_id"]) if pending else None
            # 只有满足 `verdict is None` 才进入此分支。
            if verdict is None:
                # 向调用方返回调用 `get_run`。
                return self.get_run(run_id)
            # 只有满足 `verdict == 'rejected'` 才进入此分支。
            if verdict == "rejected":
                # 将文本 `cancelled`保存到 `state['status']`。
                state["status"] = "cancelled"
                # 清除不再等待执行的工具调用，避免后续阶段重新处理。
                state["pending_tool_call"] = None
                # 写入恢复时需要的执行状态。
                self.store.save_checkpoint(run_id, state, "cancelled", "approval_rejected_recovered")
                # 向调用方返回调用 `get_run`。
                return self.get_run(run_id)
            # 将文本 `running`保存到 `state['status']`。
            state["status"] = "running"
            # 写入恢复时需要的执行状态。
            self.store.save_checkpoint(run_id, state, "running", "approval_recovered")

        # Only the drafting stage needs a model; approval recovery and tool dispatch do not.
        # 只有满足 `model is None and state['index'] == 1` 才进入此分支。
        if model is None and state["index"] == 1:
            # 将调用 `model_factory`保存到 `model`。
            model = self.model_factory()
        # 将从运行状态取循环保存到 `loop_info`。
        loop_info = state["loop"]
        # 将调用 `create`保存到 `driver`。
        driver = self.loops.create(loop_info["id"], loop_info["version"])
        # 将调用 `LoopContext`保存到 `context`。
        context = LoopContext(
            # 传入运行标识：运行标识。
            run_id=run_id,
            # 传入模型：模型。
            model=model,
            # 传入`_store`：`self`的存储。
            _store=self.store,
            # 传入工具列表：`self`的工具列表。
            tools=self.tools,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )

        # 尝试执行下方逻辑，发生异常时转交对应处理分支。
        try:
            # 遍历 `range(8)`，当前元素赋给 `_`。
            for _ in range(8):
                # 将等待异步结果：调用 `step`保存到 `outcome`。
                outcome = await driver.step(context, state)
                # 只有满足 `outcome != 'running'` 才进入此分支。
                if outcome != "running":
                    # 退出最内层循环，转到循环后的逻辑。
                    break
        # 捕获 `Exception`，按此分支处理。
        except Exception as exc:
            # 将文本 `failed`保存到 `state['status']`。
            state["status"] = "failed"
            # 将将变量插入模板生成文本保存到 `state['error']`。
            state["error"] = f"{type(exc).__name__}: {exc}"
            # 保存当前运行状态与阶段事件。
            context.checkpoint(state, "failed", "run_failed", {
                # 在当前字典中设置错误：从运行状态取错误。
                "error": state["error"],
                # 在当前字典中设置业务阶段索引：从运行状态取索引。
                "stage_index": state["index"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            })

        # 向调用方返回调用 `get_run`。
        return self.get_run(run_id)

    # 定义异步函数 `approve`。
    async def approve(self, run_id: str, approve: bool) -> dict[str, Any]:
        # 将调用 `get_run`保存到 `record`。
        record = self.store.get_run(run_id)
        # 只有满足 `record is None` 才进入此分支。
        if record is None:
            # 调用 `KeyError`。
            raise KeyError(f"Run 不存在：{run_id}")
        # 将从`record`取运行状态保存到 `state`。
        state = record["state"]
        # 将从运行状态读取待处理项工具工具调用保存到 `pending`。
        pending = state.get("pending_tool_call")
        # 只有满足 `record['status'] != 'waiting_approval' or not pending` 才进入此分支。
        if record["status"] != "waiting_approval" or not pending:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError("这个 Run 当前没有待审批的工具调用")

        # 将`'approved' if approve else 'rejected'`保存到 `verdict`。
        verdict = "approved" if approve else "rejected"
        # 调用 `set_decision`。
        self.store.set_decision(run_id, pending["invocation_id"], verdict)

        # 只有满足 `not approve` 才进入此分支。
        if not approve:
            # 将文本 `cancelled`保存到 `state['status']`。
            state["status"] = "cancelled"
            # 清除不再等待执行的工具调用，避免后续阶段重新处理。
            state["pending_tool_call"] = None
            # 写入恢复时需要的执行状态。
            self.store.save_checkpoint(run_id, state, "cancelled", "approval_rejected")
            # 向调用方返回调用 `get_run`。
            return self.get_run(run_id)

        # 将文本 `running`保存到 `state['status']`。
        state["status"] = "running"
        # 写入恢复时需要的执行状态。
        self.store.save_checkpoint(run_id, state, "running", "approval_accepted", {
            # 在当前字典中设置工具执行标识：从待处理项取工具执行标识。
            "invocation_id": pending["invocation_id"],
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
        # 向调用方返回等待异步结果：调用 `advance`。
        return await self.advance(run_id)

    # 定义异步函数 `resume`。
    async def resume(self, run_id: str) -> dict[str, Any]:
        # 将调用 `get_run`保存到 `record`。
        record = self.store.get_run(run_id)
        # 只有满足 `record is None` 才进入此分支。
        if record is None:
            # 调用 `KeyError`。
            raise KeyError(f"Run 不存在：{run_id}")
        # 只有满足 `record['status'] not in {'failed', 'running', 'waiting_approval'}` 才进入此分支。
        if record["status"] not in {"failed", "running", "waiting_approval"}:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError("只有运行中、失败或待审批的 Run 可以恢复")
        # 将从`record`取运行状态保存到 `state`。
        state = record["state"]
        # 只有满足 `record['status'] == 'waiting_approval'` 才进入此分支。
        if record["status"] == "waiting_approval":
            # 将从运行状态读取待处理项工具工具调用保存到 `pending`。
            pending = state.get("pending_tool_call")
            # 将`self.store.get_decision(pending['invocation_id']) if pending else None`保存到 `verdict`。
            verdict = self.store.get_decision(pending["invocation_id"]) if pending else None
            # 只有满足 `verdict is None` 才进入此分支。
            if verdict is None:
                # 报告参数、保存的状态或配置不符合预期。
                raise ValueError("该 Run 正在等待审批，请先提交 approve 或 reject")
        # 将文本 `running`保存到 `state['status']`。
        state["status"] = "running"
        # 调用 `pop`。
        state.pop("error", None)
        # 写入恢复时需要的执行状态。
        self.store.save_checkpoint(run_id, state, "running", "resume_requested")
        # 向调用方返回等待异步结果：调用 `advance`。
        return await self.advance(run_id)


# 声明 `AgnesHost`，把相关状态和操作放在一起。
class AgnesHost:
    # 文档字符串，说明当前类或函数的职责。
    """Composition root: install plugins, then give Core the assembled capabilities."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, model_factory: Callable[[], Any] = get_deepseek_model):
        # 将调用 `RunStore`保存到 `self.store`。
        self.store = RunStore()
        # 将调用 `ToolRegistry`保存到 `self.tool_registry`。
        self.tool_registry = ToolRegistry()
        # 将调用 `LoopRegistry`保存到 `self.loop_registry`。
        self.loop_registry = LoopRegistry()
        # 调用 `install`。
        AgnesDemoPlugin().install(self)
        # 将调用 `ToolRuntime`保存到 `self.tool_runtime`。
        self.tool_runtime = ToolRuntime(self.tool_registry, self.store)
        # 将调用 `AgnesCore`保存到 `self.core`。
        self.core = AgnesCore(
            # 传入存储：`self`的存储。
            store=self.store,
            # 传入`loops`：`self`的循环注册表。
            loops=self.loop_registry,
            # 传入工具列表：`self`的`tool_runtime`。
            tools=self.tool_runtime,
            # 传入`model_factory`：`model_factory`。
            model_factory=model_factory,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
