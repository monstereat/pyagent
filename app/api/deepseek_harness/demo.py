# 先查 plugins 看哪些能力已经装好，再用 run 触发一次需要审批的报告写入。
"""FastAPI endpoints for the DeepSeek Harness architecture demo."""

# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 获取装配好的插件和服务，多个接口可以使用同一套运行环境。
from .runtime import get_runtime

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(
    prefix="/api/v1/deepseek-harness",
    tags=["DeepSeek Harness 学习 Demo"],
)


# 开始一次新会话需要一段用户问题。
class RunRequest(BaseModel):
    # 默认问题会演示读取资料和申请写入报告。
    query: str = Field(
        default="分析本周销售额下降的原因，并生成一份报告。",
        min_length=1,
        max_length=2000,
    )


# 对会话中尚未完成的工具调用作决定。
class ApprovalRequest(BaseModel):
    # true 让工具继续，false 交回拒绝结果。
    approve: bool
    # 默认同意当前调用一次，后续请求要重新核对编号。
    level: str = Field(default="allowed-once")


# 向指定会话补充一条指令。
class SteerRequest(BaseModel):
    # 实验时显式填写非空内容，便于在事件里找到这次追加。
    content: str = Field(default="", min_length=1, max_length=2000)


@router.post(
    "/run",
    summary="同一份报告，为什么能直接读数据，写文件却要等？",
    description=(
        "看清提出工具请求、检查权限和真正执行是三个不同的步骤。\n\n"
        "在 `events` 里找读数据的 `tool/result`，再看 `pending_approval.name` 是否为 `write_report`。记下 `session_id` 供审批使用。\n\n"
        "源码入口 `runtime.py → AgentLoop.run`。"
    ),
)
# 学习程序怎样把“AI 想写文件”和“允许它写文件”分成两步。
# FakeLLM 先请求读销售数据，再请求写报告。ApprovalPlugin 根据工具的读写标记决定是否需要人同意。
# 在 runtime.py 的 AgentLoop.run 里看 waiting_approval 从哪里返回。此时已有报告正文，写文件函数还没执行。
async def run_demo(req: RunRequest) -> dict:
    # 运行到需要人审批或已有最终答复时返回。
    return await get_runtime().service("agents").run(req.query)


@router.post(
    "/runs/{session_id}/approval",
    summary="拒绝写文件后，为什么任务还能显示已完成？",
    description=(
        "区分对话已经结束和写报告真的成功了。\n\n"
        "用两次新任务分别同意、拒绝。两次都可能 `completed`，是否写成要看 `write_report` 对应的 `tool/result` 中的 `data.status` 和文件路径。\n\n"
        "源码入口 `runtime.py → AgentRegistry.approve`。"
    ),
)
# 学习为什么拒绝保存报告后，接口仍可能说这一轮已经完成。
# 看 AgentRegistry.approve。同意时给原调用登记许可，拒绝时直接给它补一条“用户拒绝”的工具结果。
# 模型拿到拒绝原因就能回答你。completed 说明这轮对话结束，文件有没有写成功，要看 write_report 的结果。
async def approve_tool(
    session_id: str, req: ApprovalRequest
) -> dict:
    # 审批前需要找回会话并确认确实有待办。
    try:
        # 把会话编号、是否同意和授权范围一起交给服务。
        return await get_runtime().service("agents").approve(
            session_id, req.approve, req.level
        )
    # 本地找不到这段会话的历史文件。
    except FileNotFoundError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/runs/{session_id}/steer",
    summary="给旧任务补一句要求，程序什么时候会读到？",
    description=(
        "理解追加指令为什么有时要等审批处理完才出现。\n\n"
        "先在已完成的会话里试。到 `events` 里找 `data.kind` 为 `steer` 的 `user/message`，确认 `data.content` 是你补充的要求。\n\n"
        "源码入口 `runtime.py → AgentLoop._pop_input`。"
    ),
)
# 学习怎样给原任务追加要求，以及为什么它有时不能马上回复。
# 比如报告正等审批，你补一句“只保留结论”。steer 先把话放到队尾，循环仍会优先处理待审批的工具。
# 看 AgentLoop.run 中 _pop_input 的位置。只有走到这里才会取出新要求，模型正在生成的文字不会被中途打断。
async def steer_tool(session_id: str, req: SteerRequest) -> dict:
    # 旧会话可能不存在或编号不正确。
    try:
        # 重新驱动循环，尚未解决的工具调用优先于新输入。
        return await get_runtime().service("agents").steer(session_id, req.content)
    # 本地找不到这段会话的历史文件。
    except FileNotFoundError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get(
    "/runs/{session_id}",
    summary="程序记了这么多步骤，哪些会发给 AI？",
    description=(
        "比较同一次运行中，开发者排错要看的记录和模型回答要用的消息。\n\n"
        "在 `events` 里找到 `step/paused`，看看 `messages` 里有没有它。审批前后再对比 `pending_tool_calls`。\n\n"
        "源码入口 `session.py → Session.derive_messages`。"
    ),
)
# 学习程序怎样从完整日志中挑出模型需要读的消息。
# 例如审批暂停要留给人排错，但模型只需要读问题、回答和工具结果。session.py 的 derive_messages 负责挑选。
# 再看 pending_tool_calls 如何按编号找出只有请求还没有结果的工具。这就是稍后要继续处理的工作。
def inspect_run(session_id: str) -> dict:
    # 查记录时不需要重新启动任务。
    try:
        # 只读取已有内容，不向模型追加问题。
        return get_runtime().service("agents").inspect(session_id)
    # 本地找不到这段会话的历史文件。
    except FileNotFoundError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 请求参数有误，把原因返回给调用者核对。
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/plugins",
    summary="插件写在前面，为什么反而最后才启动？",
    description=(
        "看一个插件怎样找到自己要用的模型、工具和会话服务。\n\n"
        "对照 `build_runtime` 中的排列和 `plugins` 的实际顺序。找出 `fake-llm-provider`，再到 `services` 里找它提供的 `llm`。\n\n"
        "源码入口 `context.py → PluginManager.mount`。"
    ),
)
# 学习多个插件互相依赖时，程序怎样决定先启动谁。
# 比如负责循环的插件排在第一，却要先有模型和工具。context.py 的 mount 会看 inject 里缺了什么。
# 缺服务的插件先等待，等其他插件把服务登记好再试。对照 build_runtime 和返回的 plugins 就能看到顺序变化。
def list_plugins() -> dict:
    # 从根环境查看插件和服务注册结果。
    context = get_runtime().context
    # 分开展示安装者、可用服务名和支持的事件处理方式。
    return {
        "plugins": context.plugin_names,
        "services": context.service_keys,
        "event_modes": ["emit", "waterfall", "parallel", "serial", "bail"],
        "note": "这是 Cordis 插件与服务依赖的 Python 教学简化版。",
    }
