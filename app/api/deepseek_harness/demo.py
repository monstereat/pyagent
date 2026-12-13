"""拿同一份销售报告做两次实验，一次同意写文件，一次拒绝，看看最后的回答有什么区别。"""

from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .runtime import getRuntime
from .team import TeamRequest, runTeam

router = APIRouter(
    prefix="/api/v1/deepseek-harness",
    tags=["DeepSeek Harness 学习 Demo"],
)


# 这里用固定的销售样例。换问题可以改变输入记录，模拟模型仍会走同一套步骤。
class RunRequest(BaseModel):
    query: str = Field(
        default="分析本周销售额下降的原因，并生成一份报告。",
        min_length=1,
        max_length=2000,
    )


# 默认只同意这一次写入，下一次请求有自己的编号。
class ApprovalRequest(BaseModel):
    approve: bool
    level: str = Field(default="allowed-once")


# 追加一句新要求时，原来的会话编号放在网址里。
class SteerRequest(BaseModel):
    content: str = Field(default="", min_length=1, max_length=2000)


@router.post(
    "/run",
    summary="同一份报告，为什么能直接读数据，写文件却要等？",
    description=(
        "看清提出工具请求、检查权限和真正执行是三个不同的步骤。\n\n"
        "在 `events` 里找读数据的 `tool/result`，再看 `pending_approval.name` 是否为 `write_report`。记下 `session_id` 供审批使用。\n\n"
        "源码入口 `runtime.py → ReactLoopAgent.turn`。"
    ),
)
# 先看为什么报告写到一半停了。读数据可以直接做，写文件要先等你点头。
# 拿返回的 session_id 做下一步。主流程在 runtime.py 的 ReactLoopAgent.turn。
async def run(req: RunRequest) -> dict:
    return await getRuntime().service("agents").run(req.query)


@router.post(
    "/runs/{session_id}/approval",
    summary="拒绝写文件后，为什么任务还能显示已完成？",
    description=(
        "区分对话已经结束和写报告真的成功了。\n\n"
        "用两次新任务分别同意、拒绝。两次都可能 `completed`，是否写成要看 `write_report` 对应的 `tool/result` 中的 `data.status` 和文件路径。\n\n"
        "源码入口 `runtime.py → AgentRegistry.approve`。"
    ),
)
# 这里演示怎样从刚才停下的地方继续。
# 同意后才执行写文件。拒绝也会给模型一条结果，让它知道文件没写成。
async def approve(
    session_id: str, req: ApprovalRequest
) -> dict:
    try:
        return await getRuntime().service("agents").approve(
            session_id, req.approve, req.level
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post(
    "/runs/{session_id}/steer",
    summary="给旧任务补一句要求，程序什么时候会读到？",
    description=(
        "理解追加指令为什么有时要等审批处理完才出现。\n\n"
        "先在已完成的会话里试。到 `events` 里找 `data.kind` 为 `steer` 的 `user/message`，确认 `data.content` 是你补充的要求。\n\n"
        "源码入口 `runtime.py → ReactLoopAgent.claim`。"
    ),
)
# 试试任务暂停时再补一句话。新要求先排队，旧的写入仍要单独审批。
async def steer(session_id: str, req: SteerRequest) -> dict:
    try:
        return await getRuntime().service("agents").steer(session_id, req.content)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get(
    "/runs/{session_id}",
    summary="程序记了这么多步骤，哪些会发给 AI？",
    description=(
        "比较同一次运行中，开发者排错要看的记录和模型回答要用的消息。\n\n"
        "在 `events` 里找到 `step/paused`，看看 `messages` 里有没有它。审批前后再对比 `pending_tool_calls`。\n\n"
        "源码入口 `session.py → Session.deriveMessages`。"
    ),
)
# 想知道文件到底写了没有？用同一个调用编号找 tool/call 和 tool/result，再看结果有没有报错。
def getSession(session_id: str) -> dict:
    try:
        return getRuntime().service("agents").inspect(session_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get(
    "/plugins",
    summary="插件写在前面，为什么反而最后才启动？",
    description=(
        "看一个插件怎样找到自己要用的模型、工具和会话服务。\n\n"
        "对照 `buildRuntime` 中的排列和 `plugins` 的实际顺序。找出 `fake-llm-provider`，再到 `services` 里找它提供的 `llm`。\n\n"
        "源码入口 `context.py → PluginManager.mount`。"
    ),
)
# 想知道模拟模型和审批功能是谁装进去的？对照返回的插件名和服务名，看 runtime.py 的 buildRuntime。
def listPlugins() -> dict:
    context = getRuntime().context
    return {
        "plugins": context.plugin_names,
        "services": context.serviceKeys,
        "event_modes": ["emit", "waterfall", "parallel", "serial", "bail"],
        "note": "这是 Cordis 插件与服务依赖的 Python 教学简化版。",
    }


# 学习怎样用同一套程序组建不同的团队。先用 sales 查销售，再用 team 加入库存助手。
# 看 children 里各自可用的工具，再关掉 monitor，确认移除计时插件不影响报告。
@router.post("/team/run", summary="销售和库存怎样分工？关掉计时插件，报告会变吗？")
async def teamReport(req: TeamRequest) -> dict:
    return await runTeam(req)


# DSH 客户端把“开会话、发消息、读记录”拆成三次调用。
# Swagger 用同名 POST 入口演示，下面只保留本地文字聊天用到的参数。
class SessionCreateRequest(BaseModel, extra="forbid"):
    """传 {} 即可。教学版不指定工作区，也不复用旧会话。"""


class TextBlock(BaseModel, extra="forbid", str_strip_whitespace=True):
    type: Literal["text"] = "text"
    text: str = Field(min_length=1, max_length=2000)


class SessionPromptRequest(BaseModel, extra="forbid"):
    sessionId: str = Field(pattern=r"^[0-9a-f]{32}$")
    # 同一次发送重试时沿用原编号。想追加新要求时换一个编号。
    requestId: str = Field(min_length=1, max_length=128, pattern=r"\S")
    mode: Literal["queue", "steer"]
    content: list[TextBlock] = Field(min_length=1, max_length=10)


class SessionAddress(BaseModel, extra="forbid"):
    kind: Literal["session"] = "session"
    sessionId: str = Field(pattern=r"^[0-9a-f]{32}$")


class SessionPageRequest(BaseModel, extra="forbid"):
    address: SessionAddress


# 学习会话和提问为什么能分开。这里只分配编号，模型还没收到任务。
@router.post("/session.create", operation_id="session.create", summary="DSH ① session.create 新建空会话")
async def create(request: SessionCreateRequest):
    session = await getRuntime().service("agents").create()
    return {"sessionId": session.session_id}


# 学习怎样往已有对话发消息。accepted 表示已接收，报告是否保存要看工具结果。
@router.post("/session.prompt", operation_id="session.prompt", summary="DSH ② session.prompt 提问或追加要求")
async def prompt(request: SessionPromptRequest):
    text = "\n".join(part.text for part in request.content)
    try:
        await getRuntime().service("agents").prompt(request.sessionId, request.requestId, request.mode, text)
    except FileNotFoundError as exc:
        raise HTTPException(404, "请先用 session.create 创建会话") from exc
    return {"accepted": True}


# 学习怎样从历史查进度。示例一次交回全部事件，cursor 表示读到了第几条记录。
@router.post("/session.page", operation_id="session.page", summary="DSH ③ session.page 查看这段会话的记录")
def page(request: SessionPageRequest):
    events = getSession(request.address.sessionId)["events"]
    return {
        "records": [{"type": "event", "event": event} for event in events],
        "cursor": events[-1]["seq"] if events else 0,
        "hasMore": False,
    }
