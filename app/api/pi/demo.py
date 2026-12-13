# 从 run_demo 开始。一次用户提问可以触发多轮模型调用，后续请求用 session_id 继续。
"""FastAPI routes for the Pi-inspired Agent Harness learning demo."""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any

# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 将模型的任务说明和实际要处理的用户资料分开传入。
from langchain_core.messages import HumanMessage, SystemMessage
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model
# 记录扩展见过的事件，并把扩展接入工具执行过程。
from .extensions import DemoAuditExtension, ExtensionRegistry
# 每次运行前把角色说明和技能目录合成模型的开场要求。
from .resources import build_system_prompt
# 实际的多轮问答和工具调用都交给这个运行器。
from .runtime import PiAgentRuntime
# 通过会话编号打开已保存的历史，供下一次请求继续使用。
from .session import SessionStore
# 准备内置的读文件、写文件和查知识卡能力。
from .tools import build_tools

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(prefix="/api/v1/pi", tags=["Pi Harness 学习 Demo"])


# 一次提问可以新开对话，也可以沿旧分支继续。
class PiRunRequest(BaseModel):
    # 默认任务会用到技能、知识卡和文件读写，适合观察完整调用过程。
    query: str = Field(
        default=(
            "先读取 skills/pi-core/SKILL.md，再查询 agent-loop 和 session-tree 知识卡。"
            "把 Pi 的核心请求链路总结到 workspace/pi-summary.md，最后读回文件并总结。"
        ),
        min_length=1,
        max_length=3000,
    )
    # 第二次提问传回原编号才能接上历史。
    session_id: str | None = None
    # 一次用户提问可能要问模型多次，限制轮数防止反复调用工具。
    max_turns: int = Field(default=6, ge=1, le=12)


# 切换分支时，路径已经指定会话，正文只需说明回到哪一条。
class PiBranchRequest(BaseModel):
    # 填历史节点的 id，工具调用编号在这里无效。
    entry_id: str = Field(min_length=1, max_length=80)


# 把最终答案和得出答案的过程一起交给 Swagger。
class PiRunResponse(BaseModel):
    # 下次追问、压缩和切分支都用它找到同一棵树。
    session_id: str
    # 模型最终回答，达到上限时也可能是停止提示。
    reply: str
    # 按发生顺序记录本次运行，从开始一直到结束。
    events: list[dict[str, Any]]
    # 每次实际尝试的工具及其参数、结果预览和错误标记。
    tool_calls: list[dict[str, Any]]
    # 从扩展角度核对它看到了哪些事件和工具调用。
    extension_audit: dict[str, Any]
    # 这里可以对照当前分支和其他分支留下的历史。
    session: dict[str, Any]


# 查询和切分支必须找到旧会话，不能输错编号就新建空会话。
def _open_existing_session(session_id: str) -> SessionStore:
    # 先检查有没有对应的历史文件。
    if not SessionStore.exists(session_id):
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在")
    # 找到文件之后还要能正确打开会话。
    try:
        # 从本地记录恢复整棵树和当前选中的末端。
        return SessionStore(session_id)
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 请求参数有误，把原因返回给调用者核对。
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# 从模型返回的不同消息格式中提取摘要正文。
def _content_text(content: Any) -> str:
    # 有的模型直接返回一整段文字。
    if isinstance(content, str):
        # 这种情况无需再拆分。
        return content
    # 另一些模型把回答分成多个内容块。
    if isinstance(content, list):
        # 只拼接标记为文本的片段，忽略其他内容。
        return "\n".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
    # 其他格式保留其可打印的文字表示。
    return str(content)


@router.post(
    "/run", response_model=PiRunResponse,
    summary="AI 要查资料时，程序怎样查完再让它回答？",
    description=(
        "看清一次提问为什么可能需要多次请求模型。\n\n"
        "用 `tool_calls` 里的 `tool_call_id` 在 `session.active_branch` 中配对请求和结果。再看 `events` 里有没有下一轮 `turn_start`。\n\n"
        "源码入口 `runtime.py → PiAgentRuntime.run`。"
    ),
)
# 学习一次提问怎样变成多轮对话。比如 AI 先说要读文件，它什么时候才真的读到正文？
# 看 runtime.py 的 PiAgentRuntime.run。程序先保存工具请求，再执行 read，把正文作为工具消息写回去。
# 下一轮模型重新读取这段历史，才有依据总结文件。用 tool_call_id 可以找到配对的请求和结果。
async def run_demo(req: PiRunRequest) -> PiRunResponse:
    # 在开始对话前先检查会话和模型是否可用。
    try:
        # 有编号就沿用它，没有就为这次对话生成新编号。
        session = SessionStore(req.session_id)
        # 准备支持工具调用的对话模型。
        model = get_deepseek_model()
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 请求参数有误，把原因返回给调用者核对。
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # 每次新建审计记录，避免混入上次请求的事件。
    audit = DemoAuditExtension()
    # 后续由这个注册表按顺序通知各个扩展。
    extensions = ExtensionRegistry([audit])
    # 把模型、历史、工具、提示词和扩展交给同一个循环管理。
    runtime = PiAgentRuntime(
        # 模型根据当前分支里的对话决定是直接回答还是先请求工具。
        model=model,
        # 用同一个会话读旧消息和写新消息，下一轮才能看到刚才的工具结果。
        session=session,
        # 先提供内置工具，PiAgentRuntime 初始化时会合并扩展提供的工具。
        tools=build_tools(),
        # 这里只加入技能目录，正文留到模型实际调用 read 再读取。
        system_prompt=build_system_prompt(),
        # 运行器稍后会询问这些扩展是否要补充提示或阻止某次调用。
        extensions=extensions,
        # 控制一次 HTTP 请求内模型能回答几轮，和历史里有几条用户问题无关。
        max_turns=req.max_turns,
    )
    # 执行失败时也要让 Swagger 看到具体原因。
    try:
        # 等待整个问答过程结束，中间可能多次调用工具。
        result = await runtime.run(req.query)
    # 捕获运行器没能自行处理的故障。
    except Exception as exc:
        # 用 502 区分运行失败和前面提交参数的问题。
        raise HTTPException(
            status_code=502,
            detail=f"Pi Demo 执行失败：{type(exc).__name__}: {exc}",
        ) from exc

    # 从运行器取答案和轨迹，从审计扩展取它亲自观察的事件。
    return PiRunResponse(
        session_id=session.session_id,
        reply=result["reply"],
        events=result["events"],
        tool_calls=result["tool_calls"],
        extension_audit={
            "events_seen": audit.events,
            "tool_calls": audit.tool_calls,
        },
        session=result["session"],
    )


@router.get(
    "/sessions/{session_id}",
    summary="同一段对话有多个版本，下一轮会沿哪条聊？",
    description=(
        "找出当前这条对话是怎样从全部历史中挑出来的。\n\n"
        "比较 `all_entries` 和 `active_branch`。后者只列当前路径，压缩过的旧消息还会在发给模型前换成摘要。\n\n"
        "源码入口 `session.py → SessionStore.get_branch`。"
    ),
)
# 学习程序怎么从一整棵会话树中选出当前正在聊的那条线。
# 假设 A 后面分别接了 B 和 C。选中 C 时，get_branch 沿 parentId 往回找到 A，再把顺序翻回来。
# 所以 all_entries 里有 A、B、C，active_branch 里只有 A、C。模型提问前还会单独处理摘要。
def get_session(session_id: str) -> dict[str, Any]:
    # 返回整棵树、当前分支和末端编号。
    return _open_existing_session(session_id).describe()


@router.post(
    "/sessions/{session_id}/branch",
    summary="回到上一条回答重新问，原来的对话会丢吗？",
    description=(
        "试试从同一条回答接着问两个不同的问题，保留两种走向。\n\n"
        "切换后看 `entry_count` 不变。带原 `session_id` 再问一次，到 `all_entries` 里找两条 `parentId` 相同的提问。\n\n"
        "源码入口 `session.py → SessionStore.branch`。"
    ),
)
# 学习怎样保留旧答案，同时从同一个问题试出另一种走向。
# 假设之前是 A 接 B。切回 A 时，branch 只改了当前位置 leaf_id，B 还在，记录总数也没变。
# 下次带同一个 session_id 调用 /run，新提问才会接到 A 下面，和 B 成为两条不同的分支。
def branch_session(session_id: str, req: PiBranchRequest) -> dict[str, Any]:
    # 只在用户指定的会话里寻找目标。
    session = _open_existing_session(session_id)
    # 目标编号可能来自另一段对话。
    try:
        # 将指定节点设为下一条消息的父节点。
        session.branch(req.entry_id)
    # 当前历史里找不到这个节点。
    except ValueError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 对比 active_branch 和 all_entries 可以看到原来的后续消息仍在。
    return session.describe()


@router.post(
    "/sessions/{session_id}/compact",
    summary="怎样把旧对话缩成摘要，又保留最后一轮原话？",
    description=(
        "理解压缩对话时，程序怎么知道哪些原话还要发给模型。\n\n"
        "同一分支先提问两次。用 `first_kept_entry_id` 找到最后一次提问，再查 `all_entries`，旧记录还在。只有一轮时返回 409。\n\n"
        "源码入口 `session.py → SessionStore.get_active_entries`。"
    ),
)
# 学习怎样让模型少读旧消息，又保留最近一轮的原话。
# 例如你问过两次，程序把第一次问答交给模型总结，用 first_kept_entry_id 标出第二次提问的位置。
# 看 session.py 的 get_active_entries。下次发送摘要和保留的消息，原来的问答仍留在历史文件里。
async def compact_session(session_id: str) -> dict[str, Any]:
    # 防止不小心给一个空会话生成摘要。
    session = _open_existing_session(session_id)
    # 只压缩当前选择的路径，不混入其他分支。
    branch = session.get_branch()
    # 按用户消息划分轮次，工具调用再多也不算下一次提问。
    user_entries = [
        entry for entry in branch
        if entry.get("type") == "message"
        and entry.get("message", {}).get("role") == "user"
    ]
    # 只有一轮时，保留最近一轮就没有旧内容可压缩。
    if len(user_entries) < 2:
        # 用 409 提醒调用者带上原 session_id 再问一次。
        raise HTTPException(
            status_code=409,
            detail="至少需要两轮用户消息，才能压缩较早的历史",
        )

    # 最后一条用户消息就是保留段的第一条。
    first_kept_entry_id = user_entries[-1]["id"]
    # 按编号找到它在当前分支中的位置。
    cut_index = next(
        index for index, entry in enumerate(branch)
        if entry.get("id") == first_kept_entry_id
    )
    # 切片不包含切点本身，所以最新提问不会被拿去摘要。
    old_entries = branch[:cut_index]
    # 把旧消息、角色和工具信息整理成模型能读的记录。
    transcript = session.format_entries(old_entries)
    # 即使有节点，也可能没有可总结的文字。
    if not transcript.strip():
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail="没有可压缩的旧历史")

    # 单独向模型发一次摘要请求，这一步可能失败。
    try:
        # 沿用项目的对话模型配置。
        model = get_deepseek_model()
        # 系统消息说明要保留的事实，用户消息最多携带前 24000 个字符。
        response = await model.ainvoke([
            SystemMessage(
                content=(
                    "你负责压缩 Agent 对话历史。保留目标、约束、关键事实、已完成工作、"
                    "关键决策和下一步。不要编造，不要遗漏仍影响后续工作的约束。"
                )
            ),
            HumanMessage(content=transcript[:24000]),
        ])
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # 其他摘要生成异常也不能当成成功压缩。
    except Exception as exc:
        # 返回失败原因，此时还没有追加摘要节点。
        raise HTTPException(
            status_code=502,
            detail=f"生成摘要失败：{type(exc).__name__}: {exc}",
        ) from exc

    # 取出生成的纯文本，方便下次作为背景插入。
    summary = _content_text(response.content)
    # 把摘要、保留起点和粗略用量写成新节点，旧消息不删除。
    entry = session.append_compaction(
        summary=summary,
        first_kept_entry_id=first_kept_entry_id,
        # 按每 4 个字符粗估一个 token，仅供观察趋势，不能作为真实计费用量。
        tokens_before=max(1, len(transcript) // 4),
    )
    # 返回新节点和保留边界，便于在 Swagger 中沿编号核对。
    return {
        "compaction_entry_id": entry["id"],
        "summary": summary,
        "first_kept_entry_id": first_kept_entry_id,
        "session": session.describe(),
    }
