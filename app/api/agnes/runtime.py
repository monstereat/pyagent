# 先沿 AgnesCore.start 找到 advance，再看 AgnesWorkflowLoop.step 每次怎样只做一个阶段。
# 阅读下方英文说明时留意，当前实现会保存 codec 标记，恢复时实际查找的是工作流名称和版本。
"""Pluggable Loop + Host/Core boundary inspired by Agnes Harness.

Teaching corrections applied over the previous version:

- Run state/status are *replayed* from the ledger; the Loop never writes a
  final status directly. Core owns the stop-gate (verifier) and the status.
- The Loop reports a structured outcome (running / parked / cancelled /
  turn-ended) instead of writing ``state["status"]``.
- Tool scheduling (``ToolRuntime``) and the authority over authorization /
  approval / effects (``ToolRuntimeExecution``) are two layers.
- Approval is a replaceable seam; if it is missing, Core fails loudly instead
  of silently skipping approval.
- Checkpoints carry a codec version so resume validates the format.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用 JSON 在 Python 对象和可存储的文本之间转换。
import json
# 为不同任务生成独立编号，后续用编号关联请求和结果。
import uuid
# 用字段描述一份记录，Python 会自动生成接收这些字段的构造方法。
from dataclasses import dataclass
# 约定工作流创建方法、模型工厂和结束检查各自接收什么数据。
from typing import Any, Callable

# 将模型的任务说明和实际要处理的用户资料分开传入。
from langchain_core.messages import HumanMessage, SystemMessage

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model
# 复用账本里的授权名称、存储方法和校验异常，保证审批与执行使用同一套含义。
from .store import (
    GRANT_ONCE,
    GRANT_PERMANENT,
    GRANT_REJECTED,
    GRANT_SESSION,
    LedgerIntegrityError,
    RunStore,
)
# 引入工具目录、统一调用入口以及实际检查权限的执行层。
from .tools import (
    ToolRegistry,
    ToolRuntime,
    ToolRuntimeExecution,
    register_demo_tools,
)

# 用稳定名字标明当前任务选择的工作流。
LOOP_ID = "agnes.workflow-demo"
# 将版本一起保存，恢复时能找到当初那套步骤。
LOOP_VERSION = "0.2.0"
# 标记检查点的数据格式，当前恢复路径没有单独校验这个标签。
CHECKPOINT_CODEC = "agnes-workflow-v1"


# 缺少必须的审批能力时用专门的错误说明配置问题。
class SeamMissingError(RuntimeError):
    """E_SEAM_MISSING teaching analogue: a required runtime seam is absent."""


# 把模型调用收在一个地方，工作流只需要提交消息和取得文字。
class ModelPort:
    """Narrow model port handed to the Loop; the Loop never owns the adapter."""

    # 宿主可以传入真实模型，也可以传入测试用的替身。
    def __init__(self, model: Any):
        # 记住本次实际使用的模型。
        self._model = model

    # 这里虽然叫 stream，但调用者要等到整份回答完成才会拿到文字。
    async def stream(self, messages: list[Any]) -> str:
        # 异步等待一次完整的模型回复。
        response = await self._model.ainvoke(messages)
        # 只提取模型生成的内容，其他用量信息不进入报告。
        content = response.content
        # 兼容模型把回答拆成多个内容块的情况。
        if isinstance(content, list):
            # 按原顺序拼接文本块，忽略非文字内容。
            return "\n".join(
                str(item.get("text", ""))
                for item in content
                if isinstance(item, dict) and item.get("type") == "text"
            )
        # 普通回答直接转成草稿文字。
        return str(content)


# 把审批决定的保存方式单独封装，以后可以换一套审批服务。
class ApprovalSeam:
    """Replaceable approval provider; the default is backed by the ledger's
    decision register. Permanent/session grants bind to the tool definition
    digest so a changed definition invalidates them."""

    # 记录决定时需要知道具体工具及其当前授权规则。
    def __init__(self, store: RunStore, registry: ToolRegistry):
        # 用户作出的选择由账本保存，恢复后仍可查询。
        self._store = store
        # 查询当初批准的是哪份工具定义。
        self._registry = registry

    # 记录的是某次调用的决定，不是给所有同名工具放行。
    def record(
        self,
        run_id: str,
        invocation_id: str,
        grant: str,
        tool_name: str,
    ) -> dict[str, Any]:
        # 从当前目录取出目标工具声明。
        spec = self._registry.resolve(tool_name)
        # 若存在，算出权限相关配置的指纹，便于以后检查是否变更。
        digest = spec.digest() if spec else None
        # 将任务、调用、授权范围和工具指纹保存在同一条决定里。
        return self._store.set_decision(run_id, invocation_id, grant, digest)


# 用字段自动生成创建工作流环境所需的方法。
@dataclass
# 工作流每走一步都通过这个对象访问模型、工具和任务记录。
class LoopContext:
    """Narrow ports supplied by Core; a Loop does not own persistence or tool
    permissions."""

    # 把本轮所有动作归到同一份报告任务下。
    run_id: str
    # 起草时通过它向模型提问。
    model: ModelPort
    # 保存事件和阶段进度的实际对象。
    _store: RunStore
    # 所有工具调用都先经过统一入口。
    tools: ToolRuntime

    # 只想告诉外部某一步开始时，用普通事件即可。
    def emit(self, event_type: str, payload: dict[str, Any] | None = None) -> None:
        # 自动带上当前任务编号，避免每一步都手动传入。
        self._store.record_event(self.run_id, event_type, payload)

    # 阶段结束时需要保存下次可以直接接着执行的完整数据。
    def checkpoint(
        self,
        state: dict[str, Any],
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        # 这里记录中间进度，最终是否完成仍由 Core 判断。
        self._store.save_checkpoint(self.run_id, state, "running", event_type, payload)

    # 工作流提出要做的操作，但不直接调用写文件函数。
    def execute_tool(
        self,
        invocation_id: str,
        name: str,
        args: dict[str, Any],
    ) -> dict[str, Any]:
        # 把任务编号和调用编号一起交给工具层，方便查权限和历史结果。
        return self.tools.execute({
            "invocation_id": invocation_id,
            "run_id": self.run_id,
            "name": name,
            "args": args,
        })


# 一份报告依次经过取证、起草、申请发布和结束检查。
class AgnesWorkflowLoop:
    """A deterministic business workflow: collect -> draft -> approved publish.

    The Loop only chooses the next edge; it reports an outcome string and never
    writes the final run status. ``turn-ended`` means "I have nothing left to
    do", and Core's stop-gate decides whether the run is actually complete.
    """

    # 每次只推进一个阶段，把是否继续或等待交给 Core 决定。
    async def step(self, ctx: LoopContext, state: dict[str, Any]) -> str:
        # 从检查点找出下一步要做什么。
        index = state["index"]
        # 后续直接修改同一份任务数据，保存进度时一起写回。
        data = state["data"]

        # 全新任务先准备证据。
        if index == 0:
            # 留下取证开始的事件，方便判断卡在读取还是起草。
            ctx.emit("stage_started", {"stage": "collect_evidence"})
            # 用固定的取证编号请求本地样例，恢复时可以找到对应结果。
            result = ctx.execute_tool(
                invocation_id=f"{ctx.run_id}:lookup:v1",
                name="lookup_business_context",
                args={"query": state["query"]},
            )
            # 没有可靠证据就不能继续编写报告。
            if result["status"] != "completed":
                # 让外层记录取证失败，避免模型凭空推测。
                raise RuntimeError(f"读取模拟业务数据失败：{result}")
            # 保存实际拿到的销售和库存资料。
            data["evidence"] = result["result"]
            # 下次进入时从起草开始，不再取一次数据。
            state["index"] = 1
            # 在请求模型前保存证据，起草失败后还能继续使用。
            ctx.checkpoint(state, "stage_completed", {"stage": "collect_evidence"})
            # 告诉 Core 可以马上走下一步。
            return "running"

        # 证据已有，此时才需要模型生成报告。
        if index == 1:
            # 在轨迹里区分开始调用模型和已经拿到回答。
            ctx.emit("stage_started", {"stage": "draft_analysis"})
            # 把数字和说明转成保留中文的文字，方便放入消息。
            evidence = json.dumps(data["evidence"], ensure_ascii=False)
            # 系统要求限制分析范围，用户消息带上问题和实际数据。
            draft = await ctx.model.stream([
                SystemMessage(content=(
                    "你是企业业务分析师。只依据给定的模拟证据分析，不要编造数据。"
                    "区分已知事实、可能原因和待验证假设。用简洁中文输出：结论、证据、原因判断、"
                    "建议动作、风险与待验证事项。不要执行任何真实业务操作。"
                )),
                HumanMessage(content=(
                    f"用户问题：{state['query']}\n"
                    f"模拟证据：{evidence}\n"
                    "请生成一份可供人工审核的分析报告。"
                )),
            ])
            # 只有空格或换行也算没有生成报告。
            if not draft.strip():
                # 让错误停在起草阶段，避免提交空白报告。
                raise RuntimeError("模型没有生成报告内容")
            # 只保留前 20000 个字符，与写入工具接受的长度一致。
            data["draft"] = draft[:20000]
            # 后续进入发布阶段，恢复时无需再次让模型起草。
            state["index"] = 2
            # 保存本次草稿和长度，供审批时查看。
            ctx.checkpoint(state, "stage_completed", {
                "stage": "draft_analysis",
                "draft_characters": len(data["draft"]),
            })
            # 让 Core 继续准备发布请求。
            return "running"

        # 生成草稿后和用户同意后都会进入这一步。
        if index == 2:
            # 先检查上次暂停前是否已经保存过发布参数。
            pending = state.get("pending_tool_call")
            # 只有首次来到这一步才组装调用。
            if pending is None:
                # 让发布编号与任务绑定，正文用刚生成的那份草稿。
                pending = {
                    "invocation_id": f"{ctx.run_id}:publish:v1",
                    "name": "publish_report",
                    # 审批后要继续用这一份正文，不能重新要求模型生成另一份。
                    "args": {"content": data["draft"]},
                }
                # 把编号和参数保留在进度里，等待审批期间不能丢失。
                state["pending_tool_call"] = pending
                # 先保存将要执行的内容，再交给工具检查权限。
                ctx.checkpoint(state, "tool_call_prepared", {
                    "invocation_id": pending["invocation_id"],
                    "tool": pending["name"],
                })

            # 第一次调用可能要求审批，恢复时使用同一编号和参数再次检查。
            result = ctx.execute_tool(
                pending["invocation_id"], pending["name"], pending["args"]
            )
            # 没有得到足够的许可就停在这里。
            if result["status"] == "approval_required":
                # 标记本次在等人的决定，和结果未知分开。
                state["park_reason"] = "approval"
                # 把暂停请求交给 Core，由它保存正式等待状态。
                return "parked"
            # 人工拒绝或工具规则不允许时都不能发布。
            if result["status"] in {"rejected", "denied"}:
                # 清除待办，避免下次又要求批准同一操作。
                state["pending_tool_call"] = None
                # 有具体原因就保留，否则按工具拒绝处理。
                state["cancel_reason"] = result.get("reason") or "tool_rejected"
                # 请 Core 记录取消，本次不会走成功验收。
                return "cancelled"
            # 工具可能已写出报告但没有确定结果，不能直接重做。
            if result["status"] in {"reconciliation_required", "unknown"}:
                # 指出需要查清已经发生的事实。
                state["park_reason"] = "reconciliation"
                # 保留原调用编号，方便稍后人工核对。
                return "parked"
            # 前面几种已知情况之外，只有确认完成才能继续。
            if result["status"] != "completed":
                # 意外的工具状态交给 Core 记录为失败。
                raise RuntimeError(f"报告发布未执行：{result}")

            # 保存报告路径等结果，后面的验收会检查这里。
            data["published"] = result["result"]
            # 这次调用已有结果，不再需要人工答复。
            state["pending_tool_call"] = None
            # 移动到最后的结束检查阶段。
            state["index"] = 3
            # 把发布结果保存到检查点，防止恢复时又写一次。
            ctx.checkpoint(state, "stage_completed", {
                "stage": "publish_report",
                "path": result["result"].get("path"),
            })
            # 还有收尾步骤，暂时不能宣布完成。
            return "running"

        # 正常发布或人工确认已写入之后都到这里。
        if index == 3:
            # 发出准备结束的通知并附上发布信息。
            ctx.emit("turn_ending", {"report": data.get("published")})
            # 业务步骤已经走完，是否真正合格由 Core 验收。
            return "turn-ended"

        # 无法识别的步骤编号应明确报错，不能猜下一步。
        raise RuntimeError(f"未知 Workflow 阶段：{index}")


# 约定只需要调用这个函数就能得到一份新的工作流实例。
LoopFactory = Callable[[], AgnesWorkflowLoop]


# 按名字和版本保存不同工作流的创建方法。
class LoopRegistry:
    """Provider registry: Host selects a Loop by pinned id/version/codec and
    records its checkpoint mode."""

    # 先建空目录，后续由插件登记业务流程。
    def __init__(self):
        # 每个版本同时记录创建方法与保存进度的方式。
        self._entries: dict[tuple[str, str], tuple[LoopFactory, str]] = {}

    # 让宿主知道如何启动某个指定版本的流程。
    def register(
        self,
        loop_id: str,
        version: str,
        factory: LoopFactory,
        checkpoint_mode: str = "ledger",
    ) -> None:
        # 这里只接受账本或驱动两种模式标签。
        if checkpoint_mode not in {"ledger", "driver"}:
            # 启动时就提示未知配置，避免以后读错。
            raise ValueError(f"非法 checkpointMode：{checkpoint_mode}")
        # 同名的两个版本可以共存，恢复时按这一对值选择。
        key = (loop_id, version)
        # 同名同版本不能装入两个不同实现。
        if key in self._entries:
            # 明确指出发生冲突的流程和版本。
            raise ValueError(f"Loop 重复注册：{loop_id}@{version}")
        # 此处仅登记创建方法和模式，暂不启动工作流。
        self._entries[key] = (factory, checkpoint_mode)

    # 恢复时根据检查点里的名字和版本重建执行对象。
    def create(self, loop_id: str, version: str) -> AgnesWorkflowLoop:
        # 精确查找原版本，不能随意换成新版。
        entry = self._entries.get((loop_id, version))
        # 当前宿主可能没有安装旧任务需要的版本。
        if entry is None:
            # 提示缺少哪个工作流，避免沿错误步骤恢复。
            raise ValueError(f"没有注册 Loop：{loop_id}@{version}")
        # 元组第一项是函数，末尾的小括号现在才调用它。
        return entry[0]()

    # 查询某个版本登记过的进度保存方式。
    def checkpoint_mode(self, loop_id: str, version: str) -> str:
        # 沿用与创建工作流相同的索引。
        entry = self._entries.get((loop_id, version))
        # 没有登记就无法说明该版本采用什么模式。
        if entry is None:
            # 返回缺少的具体版本信息。
            raise ValueError(f"没有注册 Loop：{loop_id}@{version}")
        # 第二项保存模式名称，当前演示只记录这项配置。
        return entry[1]


# 把销售报告业务集中在插件里，Core 无需知道具体工具名称。
class AgnesDemoPlugin:
    """A tiny plugin that contributes one Loop and two tools to the Host."""

    # 宿主创建时调用一次，装好这个示例需要的能力。
    def install(self, host: "AgnesHost") -> None:
        # 登记取证和保存报告两个工具。
        register_demo_tools(host.tool_registry)
        # 登记报告工作流及其版本，恢复时可以按原版本创建。
        host.loop_registry.register(
            LOOP_ID, LOOP_VERSION, AgnesWorkflowLoop, checkpoint_mode="driver"
        )


# 约定验收通过返回 None，有问题就返回具体原因。
Verifier = Callable[[dict[str, Any]], str | None]


# 工作流说自己结束以后，再看是否有发布记录。
def default_verifier(state: dict[str, Any]) -> str | None:
    """Stop-gate: the run is only complete if a report was actually published."""
    # 查找写入结果或人工确认留下的资料。
    published = state.get("data", {}).get("published")
    # 没有报告信息时不能判定成功。
    if not published:
        # 返回给 Core 作为结束被阻止的理由。
        return "报告尚未发布"
    # 存在发布信息就算通过，此处不重新读取磁盘文件。
    return None


# 负责把业务流程的下一步建议变成可以持久保存的任务状态。
class AgnesCore:
    """Core coordinator: owns status, the stop-gate, and the required seams."""

    # 通过参数接入存储、工作流、模型、审批和验收能力。
    def __init__(
        self,
        store: RunStore,
        loops: LoopRegistry,
        registry: ToolRegistry,
        model_factory: Callable[[], Any] = get_deepseek_model,
        approval: ApprovalSeam | None = None,
        verifier: Verifier | None = None,
    ):
        # 每次推进都从这份记录找回当前进度。
        self.store = store
        # 用已有工作流目录恢复原版本。
        self.loops = loops
        # 工具目录决定哪些实际操作可执行。
        self.registry = registry
        # 保留创建模型的方法，恢复发布阶段时无需再向模型提问。
        self.model_factory = model_factory
        # 由安装的审批服务记录用户选择。
        self.approval = approval
        # 可以自定义验收，默认只检查是否有发布结果。
        self.verifier = verifier or default_verifier
        # 工具执行层要同时核对注册信息与已保存的决定。
        self.tool_execution = ToolRuntimeExecution(registry, store)
        # 给工作流提供统一的调用入口，里面仍经过上面的检查。
        self.tool_runtime = ToolRuntime(self.tool_execution)

    # 接受用户的审批决定前先确认有地方记录它。
    def _require_approval(self) -> None:
        # 如果宿主没有安装审批实现。
        if self.approval is None:
            # 明确报错，防止在没有审批服务时默认放行。
            raise SeamMissingError(
                "缺少审批 seam：不能记录审批结果。请先在 Host 装配 ApprovalSeam。"
            )

    # 查询最新状态，并把历史和完整性检查一起给调用者。
    def get_run(self, run_id: str) -> dict[str, Any]:
        # 读取最后一次包含完整状态的事件。
        record = self.store.get_run(run_id)
        # 从未创建过这个编号时无法展示任务。
        if record is None:
            # 让 HTTP 层向调用者报告未找到。
            raise KeyError(f"Run 不存在：{run_id}")
        # 返回任务信息之前先检查历史是否能前后对上。
        try:
            # 按保存顺序重算每条记录的指纹。
            self.store.verify_integrity(run_id)
            # 所有已读取的记录都通过检查。
            integrity_ok = True
        # 发现内容或相邻指纹有不一致。
        except LedgerIntegrityError:
            # 保留记录供排查，同时在响应中明确指出未通过。
            integrity_ok = False
        # 在当前状态之外附上检查结果和完整轨迹。
        return {
            **record,
            "integrity_ok": integrity_ok,
            "events": self.store.get_events(run_id),
        }

    # 收到全新问题时建立第一份进度。
    async def start(self, query: str) -> dict[str, Any]:
        # 任务编号贯穿取证、起草、审批和最终文件名。
        run_id = uuid.uuid4().hex
        # 保存选定流程、输入问题和起始步骤，此时还没有待审批动作。
        state = {
            "loop": {"id": LOOP_ID, "version": LOOP_VERSION},
            "codec": CHECKPOINT_CODEC,
            "query": query,
            # 从取证开始。完成一个阶段后先改成下一阶段的编号，再把进度保存起来。
            "index": 0,
            "data": {},
            # 起草前还没有要让人批准的操作，准备发布时才填入调用参数。
            "pending_tool_call": None,
        }
        # 先写下正在运行的起点，后面才有历史可查。
        self.store.create_run(run_id, {**state, "status": "running"})
        # 调用宿主提供的方法获得起草用模型。
        model = self.model_factory()
        # 把新建的任务交给和恢复操作共用的推进逻辑。
        return await self.advance(run_id, model=model)

    # 新建、批准和恢复都从最新记录判断能否继续。
    async def advance(self, run_id: str, model: Any | None = None) -> dict[str, Any]:
        # 每次都重新读账本，不能只相信上次请求留下的内存值。
        record = self.store.get_run(run_id)
        # 缺少进度就不知道该从哪一步开始。
        if record is None:
            # 指出无法恢复的任务编号。
            raise KeyError(f"Run 不存在：{run_id}")
        # 取出工作流要用的草稿、步骤位置和待办调用。
        state = record["state"]
        # 先看整个任务是否仍可推进。
        status = record["status"]

        # 已完成、验收受阻或已取消的任务都不再向前走。
        if status in {"completed", "blocked", "cancelled"}:
            # 只展示最终结果，避免再次执行写操作。
            return self.get_run(run_id)

        # 如果上次是因为没有授权而暂停。
        if status == "waiting_approval":
            # 找到当时那一项写入请求。
            pending = state.get("pending_tool_call")
            # 没有请求或还没收到决定就不能继续发布。
            if not pending or self.store.get_decision(pending["invocation_id"]) is None:
                # 原样返回等待状态，不会自动同意。
                return self.get_run(run_id)
        # 另一个暂停原因是操作结果还没有查清。
        elif status == "waiting_reconciliation":
            # 只要还有明确标成未知的执行记录。
            if self.store.get_unknown_effects(run_id):
                # 继续等待人工核实，不盲目重试。
                return self.get_run(run_id)

        # 从起草阶段恢复且调用者没带模型时才需要补建。
        if model is None and state["index"] == 1:
            # 为这次重新起草准备模型。
            model = self.model_factory()
        # 取出初次创建时选定的流程和版本。
        loop_info = state["loop"]
        # 按原版本创建工作流对象，进度仍沿用旧状态。
        driver = self.loops.create(loop_info["id"], loop_info["version"])
        # 组装这次工作流可用的模型、任务编号、记录和工具。
        context = LoopContext(
            run_id=run_id,
            model=ModelPort(model),
            _store=self.store,
            tools=self.tool_runtime,
        )

        # 实际运行步骤出现异常时要保留失败位置。
        try:
            # 单次推进最多走 8 步，防止工作流一直要求继续。
            for _ in range(8):
                # 等待一个业务阶段完成，读取它建议的后续动作。
                outcome = await driver.step(context, state)
                # 刚完成一个中间步骤，还有下一步。
                if outcome == "running":
                    # 使用刚更新过的 index 继续执行。
                    continue
                # 工作流需要等外部提供决定或证据。
                if outcome == "parked":
                    # 查看暂停原因，缺省按等待审批处理。
                    reason = state.get("park_reason") or "approval"
                    # 把内部原因换成接口可以区分的两种等待状态。
                    parked_status = (
                        "waiting_approval" if reason == "approval"
                        else "waiting_reconciliation"
                    )
                    # 连同当时的待办调用一起保存，下一次请求可据此继续。
                    self.store.save_checkpoint(
                        run_id, state, parked_status, "run_parked", {"reason": reason}
                    )
                    # 暂停时立即交还控制权，不在请求里一直等待。
                    break
                # 出现明确拒绝等取消原因。
                if outcome == "cancelled":
                    # 把取消原因和结束位置一并交给账本。
                    self.store.save_checkpoint(
                        run_id, state, "cancelled", "run_cancelled",
                        {"reason": state.get("cancel_reason")},
                    )
                    # 取消后不能再走成功验收。
                    break
                # 业务流程表示没有更多步骤。
                if outcome == "turn-ended":
                    # Core 独立检查发布条件，这里才决定任务能否完成。
                    verdict = self.verifier(state)
                    # 没有返回拒绝原因代表验收通过。
                    if verdict is None:
                        # 记下最终完成状态及报告资料。
                        self.store.save_checkpoint(
                            run_id, state, "completed", "run_completed",
                            {"report": state.get("data", {}).get("published")},
                        )
                    # 业务步骤虽然走完，但验收还有问题。
                    else:
                        # 以 blocked 保存具体原因，便于区别于执行异常。
                        self.store.save_checkpoint(
                            run_id, state, "blocked", "run_blocked", {"reason": verdict}
                        )
                    # 无论验收是否通过都停止推进。
                    break
                # 不认识的工作流返回值不能当作正常完成。
                raise RuntimeError(f"未知 Loop outcome：{outcome}")
        # 当前步骤抛出异常时，保留已经做过的工作。
        except Exception as exc:
            # 保存异常信息及阶段编号，供排错和以后恢复。
            self.store.save_checkpoint(run_id, state, "failed", "run_failed", {
                "error": f"{type(exc).__name__}: {exc}",
                "stage_index": state["index"],
            })

        # 从账本重新取出最终状态，HTTP 成功仍要看其中的 status。
        return self.get_run(run_id)

    # 处理用户对当前待办的批准或拒绝。
    async def approve(self, run_id: str, approve: bool, grant: str = GRANT_ONCE) -> dict[str, Any]:
        # 先确认用户操作的是哪个任务。
        record = self.store.get_run(run_id)
        # 任务必须已经存在。
        if record is None:
            # 让接口返回找不到这份报告。
            raise KeyError(f"Run 不存在：{run_id}")
        # 从检查点取回原草稿和执行位置。
        state = record["state"]
        # 取得当时要执行的确切工具和参数。
        pending = state.get("pending_tool_call")
        # 既要处于等待审批状态，也要能找到原始调用。
        if record["status"] != "waiting_approval" or not pending:
            # 重复审批或状态不符时拒绝这次操作。
            raise ValueError("这个 Run 当前没有待审批的工具调用")

        # 确认审批服务能够保存决定，缺失时不放行。
        self._require_approval()
        # 如果用户明确表示不同意。
        if not approve:
            # 按原调用编号记录拒绝，不能误当成还没决定。
            self.approval.record(run_id, pending["invocation_id"], GRANT_REJECTED, pending["name"])
            # 撤下这条发布待办。
            state["pending_tool_call"] = None
            # 把任务标为取消，保留拒绝原因和原草稿。
            self.store.save_checkpoint(
                run_id, state, "cancelled", "run_cancelled",
                {"reason": "tool_approval_rejected"},
            )
            # 把取消后的记录交还用户，不再调用写入工具。
            return self.get_run(run_id)

        # 同意时保存选择的授权范围，并关联待执行调用。
        self.approval.record(run_id, pending["invocation_id"], grant, pending["name"])
        # 继续原任务，工具执行层会核对这份许可再写文件。
        return await self.advance(run_id)

    # 执行结果不明时，把人工查到的事实补到原任务上。
    async def reconcile(self, run_id: str, happened: bool) -> dict[str, Any]:
        # 先确认这次核实属于哪份报告。
        record = self.store.get_run(run_id)
        # 不能为不存在的任务补结果。
        if record is None:
            # 把未找到的任务编号交给接口。
            raise KeyError(f"Run 不存在：{run_id}")
        # 找回当时保留的业务阶段和资料。
        state = record["state"]
        # 找到还没有确定结果的原调用。
        pending = state.get("pending_tool_call")
        # 手里必须有待核实的调用才能继续。
        if not pending:
            # 已经处理完成或没有待办时提示冲突。
            raise ValueError("这个 Run 当前没有待核对的工具调用")
        # 用这次操作的固定编号查执行事实。
        invocation_id = pending["invocation_id"]
        # 读取当初发出操作后留下的状态。
        effect = self.store.get_effect(invocation_id)
        # 记录必须存在且属于当前任务。
        if effect is None or effect["run_id"] != run_id:
            # 防止把别的任务的结果当成本次结论。
            raise KeyError(f"effect 不存在：{invocation_id}")
        # 只有明确标为结果未知的调用允许人工补记。
        if effect["status"] != "unknown":
            # 不能通过核对接口更改已经确定的事实。
            raise ValueError("只有状态为 unknown 的 effect 需要人工核对")

        # 人工确认报告已经写出时走这里。
        if happened:
            # 先在执行记录中保存已发生的结论。
            self.store.reconcile_effect(invocation_id, True)
            # 用人工确认信息代替丢失的工具回执，未必能恢复原来的路径。
            state["data"]["published"] = {
                "reconciled": True,
                "happened": True,
                "invocation_id": invocation_id,
            }
            # 已经确认结果，移除待核对调用。
            state["pending_tool_call"] = None
            # 直接进入收尾，避免重复写文件。
            state["index"] = 3
            # 保存人工确认后的新进度和调用编号。
            self.store.save_checkpoint(
                run_id, state, "running", "effect_reconciled",
                {"invocation_id": invocation_id, "happened": True},
            )
            # 继续执行验收，决定是否可以完成。
            return await self.advance(run_id)

        # 走到这里表示已经确认操作没有发生。
        self.store.reconcile_effect(invocation_id, False)
        # 清除原待办，不再自动尝试发布。
        state["pending_tool_call"] = None
        # 记录取消的原因是确认未发生。
        state["cancel_reason"] = "effect_did_not_happen"
        # 用取消状态结束这次运行，保留人工判断。
        self.store.save_checkpoint(
            run_id, state, "cancelled", "run_cancelled",
            {"reason": "effect_did_not_happen"},
        )
        # 返回更新后的完整进度和轨迹。
        return self.get_run(run_id)

    # 在不提交新问题也不给新权限的情况下，从原进度继续。
    async def resume(self, run_id: str) -> dict[str, Any]:
        # 恢复前重新确认上一次停在什么位置。
        record = self.store.get_run(run_id)
        # 如果记录不存在，就没有恢复依据。
        if record is None:
            # 让接口告知调用者编号有误。
            raise KeyError(f"Run 不存在：{run_id}")
        # 只允许尚可继续的任务进入恢复逻辑。
        if record["status"] not in {"failed", "running", "waiting_approval", "waiting_reconciliation"}:
            # 已结束的任务不能用恢复接口重新执行。
            raise ValueError("只有运行中、失败或待审批/待核对的 Run 可以恢复")
        # 如果还在等用户批准，要特别检查决定是否已保存。
        if record["status"] == "waiting_approval":
            # 取回当时准备发布的操作。
            pending = record["state"].get("pending_tool_call")
            # 有待办却没有对应决定，说明仍缺少人工许可。
            if pending and self.store.get_decision(pending["invocation_id"]) is None:
                # 提示先去审批接口，恢复本身不能替人同意。
                raise ValueError("该 Run 正在等待审批，请先提交 approve 或 reject")
        # 交回统一推进方法，它还会检查是否有结果未知的操作。
        return await self.advance(run_id)


# 在应用启动使用时把各部分接起来，让接口只需访问 core。
class AgnesHost:
    """Composition root: install plugins and required seams, then build Core."""

    # 默认复用项目的模型工厂，离线实验可以传入模拟模型。
    def __init__(self, model_factory: Callable[[], Any] = get_deepseek_model):
        # 准备任务进度、权限决定和执行记录共用的 SQLite 存储。
        self.store = RunStore()
        # 先建空工具目录，等待业务插件提供实现。
        self.tool_registry = ToolRegistry()
        # 再建工作流目录，供恢复时根据原版本选择。
        self.loop_registry = LoopRegistry()
        # 登记实际可执行的取证、报告工具和工作流。
        AgnesDemoPlugin().install(self)
        # 审批和执行使用相同的工具目录和数据库，双方才能查到同一份决定。
        self.approval = ApprovalSeam(self.store, self.tool_registry)
        # 把准备好的对象交给 Core，后续启动、审批、恢复和核对都从这里进入。
        self.core = AgnesCore(
            store=self.store,
            loops=self.loop_registry,
            registry=self.tool_registry,
            model_factory=model_factory,
            approval=self.approval,
        )
