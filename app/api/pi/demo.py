# 提供 Agent 执行、会话查询、历史分支与手动压缩接口。
"""FastAPI routes for the Pi-inspired Agent Harness learning demo."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 从 `typing` 导入 `Any`。
from typing import Any

# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `langchain_core.messages` 导入 `HumanMessage`、`SystemMessage`。
from langchain_core.messages import HumanMessage, SystemMessage
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model
# 从 `.extensions` 导入 `DemoAuditExtension`、`ExtensionRegistry`。
from .extensions import DemoAuditExtension, ExtensionRegistry
# 从 `.resources` 导入 `build_system_prompt`。
from .resources import build_system_prompt
# 从 `.runtime` 导入 `PiAgentRuntime`。
from .runtime import PiAgentRuntime
# 从 `.session` 导入 `SessionStore`。
from .session import SessionStore
# 从 `.tools` 导入 `build_tools`。
from .tools import build_tools

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(prefix="/api/v1/pi", tags=["Pi Harness 学习 Demo"])


# 声明 `PiRunRequest`，为 FastAPI 校验数据并生成文档结构。
class PiRunRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(
        # 传入缺省时使用的值：本行定义的文本。
        default=(
            # 本行定义的文本。
            "先读取 skills/pi-core/SKILL.md，再查询 agent-loop 和 session-tree 知识卡。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "把 Pi 的核心请求链路总结到 workspace/pi-summary.md，最后读回文件并总结。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
        # 传入最小长度：`1`。
        min_length=1,
        # 传入最大长度：`3000`。
        max_length=3000,
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 声明会话标识的类型，初始值由空值 `None`给出。
    session_id: str | None = None
    # 声明`max_turns`的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    max_turns: int = Field(default=6, ge=1, le=12)


# 声明 `PiBranchRequest`，为 FastAPI 校验数据并生成文档结构。
class PiBranchRequest(BaseModel):
    # 声明历史记录标识的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    entry_id: str = Field(min_length=1, max_length=80)


# 声明 `PiRunResponse`，为 FastAPI 校验数据并生成文档结构。
class PiRunResponse(BaseModel):
    # 声明会话标识的类型。
    session_id: str
    # 声明最终回答的类型。
    reply: str
    # 声明事件列表的类型。
    events: list[dict[str, Any]]
    # 声明工具工具调用列表的类型。
    tool_calls: list[dict[str, Any]]
    # 声明`extension_audit`的类型。
    extension_audit: dict[str, Any]
    # 声明会话的类型。
    session: dict[str, Any]


# 定义函数 `_open_existing_session`。
def _open_existing_session(session_id: str) -> SessionStore:
    # 只有满足 `not SessionStore.exists(session_id)` 才进入此分支。
    if not SessionStore.exists(session_id):
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail="Session 不存在")
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回调用 `SessionStore`。
        return SessionStore(session_id)
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# 定义函数 `_content_text`。
def _content_text(content: Any) -> str:
    # 只有满足 `isinstance(content, str)` 才进入此分支。
    if isinstance(content, str):
        # 向调用方返回正文。
        return content
    # 只有满足 `isinstance(content, list)` 才进入此分支。
    if isinstance(content, list):
        # 向调用方返回用指定分隔符连接文本。
        return "\n".join(
            # 转换为字符串。
            str(item.get("text", ""))
            # 为前面的推导表达式逐项提供输入。
            for item in content
            # 仅保留符合此条件的元素。
            if isinstance(item, dict) and item.get("type") == "text"
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
    # 向调用方返回转换为字符串。
    return str(content)


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/run", response_model=PiRunResponse, summary="运行 Pi Agent Loop Demo")
# 定义异步函数 `run_demo`。
async def run_demo(req: PiRunRequest) -> PiRunResponse:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 将调用 `SessionStore`保存到 `session`。
        session = SessionStore(req.session_id)
        # 将取得项目配置的 DeepSeek 模型对象保存到 `model`。
        model = get_deepseek_model()
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # 将调用 `DemoAuditExtension`保存到 `audit`。
    audit = DemoAuditExtension()
    # 将调用 `ExtensionRegistry`保存到 `extensions`。
    extensions = ExtensionRegistry([audit])
    # 将调用 `PiAgentRuntime`保存到 `runtime`。
    runtime = PiAgentRuntime(
        # 传入模型：模型。
        model=model,
        # 传入会话：会话。
        session=session,
        # 传入工具列表：调用 `build_tools`。
        tools=build_tools(),
        # 传入系统提示词：调用 `build_system_prompt`。
        system_prompt=build_system_prompt(),
        # 传入扩展列表：扩展列表。
        extensions=extensions,
        # 传入`max_turns`：本次请求的`max_turns`。
        max_turns=req.max_turns,
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 将等待异步结果：调用 `run`保存到 `result`。
        result = await runtime.run(req.query)
    # 捕获 `Exception`，按此分支处理。
    except Exception as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(
            # 传入`status_code`：`502`。
            status_code=502,
            # 传入`detail`：将变量插入模板生成文本。
            detail=f"Pi Demo 执行失败：{type(exc).__name__}: {exc}",
        # `exc`。
        ) from exc

    # 向调用方返回调用 `PiRunResponse`。
    return PiRunResponse(
        # 传入会话标识：会话的会话标识。
        session_id=session.session_id,
        # 传入最终回答：从结果取最终回答。
        reply=result["reply"],
        # 传入事件列表：从结果取事件列表。
        events=result["events"],
        # 传入工具工具调用列表：从结果取工具工具调用列表。
        tool_calls=result["tool_calls"],
        # 传入`extension_audit`：按下列键值组装字典。
        extension_audit={
            # 在当前字典中设置`events_seen`：`audit`的事件列表。
            "events_seen": audit.events,
            # 在当前字典中设置工具工具调用列表：`audit`的工具工具调用列表。
            "tool_calls": audit.tool_calls,
        # 结束当前参数列表或数据容器，回到外层表达式。
        },
        # 传入会话：从结果取会话。
        session=result["session"],
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 将下方处理函数登记到 FastAPI 路由。
@router.get("/sessions/{session_id}", summary="查看 Session JSONL 树与当前分支")
# 定义函数 `get_session`。
def get_session(session_id: str) -> dict[str, Any]:
    # 向调用方返回调用 `describe`。
    return _open_existing_session(session_id).describe()


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/sessions/{session_id}/branch", summary="从历史 entry 创建新分支")
# 定义函数 `branch_session`。
def branch_session(session_id: str, req: PiBranchRequest) -> dict[str, Any]:
    # 将调用 `_open_existing_session`保存到 `session`。
    session = _open_existing_session(session_id)
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 调用 `branch`。
        session.branch(req.entry_id)
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 向调用方返回调用 `describe`。
    return session.describe()


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/sessions/{session_id}/compact", summary="摘要旧历史并保留最近一轮")
# 定义异步函数 `compact_session`。
async def compact_session(session_id: str) -> dict[str, Any]:
    # 将调用 `_open_existing_session`保存到 `session`。
    session = _open_existing_session(session_id)
    # 将调用 `get_branch`保存到 `branch`。
    branch = session.get_branch()
    # 将遍历来源并按表达式提取所需数据保存到 `user_entries`。
    user_entries = [
        # 历史记录。
        entry for entry in branch
        # 仅保留符合此条件的元素。
        if entry.get("type") == "message"
        # `entry.get('message', {}).get('role') == 'user'`。
        and entry.get("message", {}).get("role") == "user"
    # 结束当前参数列表或数据容器，回到外层表达式。
    ]
    # 只有满足 `len(user_entries) < 2` 才进入此分支。
    if len(user_entries) < 2:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(
            # 传入`status_code`：`409`。
            status_code=409,
            # 传入`detail`：文本 `至少需要两轮用户消息，才能压缩较早的历史`。
            detail="至少需要两轮用户消息，才能压缩较早的历史",
        # 结束当前参数列表或数据容器，回到外层表达式。
        )

    # 将从从`user_entries`取`-1`取标识保存到 `first_kept_entry_id`。
    first_kept_entry_id = user_entries[-1]["id"]
    # 将调用 `next`保存到 `cut_index`。
    cut_index = next(
        # 索引。
        index for index, entry in enumerate(branch)
        # 仅保留符合此条件的元素。
        if entry.get("id") == first_kept_entry_id
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 将从会话分支取`:cut_index`保存到 `old_entries`。
    old_entries = branch[:cut_index]
    # 将调用 `format_entries`保存到 `transcript`。
    transcript = session.format_entries(old_entries)
    # 只有满足 `not transcript.strip()` 才进入此分支。
    if not transcript.strip():
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=409, detail="没有可压缩的旧历史")

    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 将取得项目配置的 DeepSeek 模型对象保存到 `model`。
        model = get_deepseek_model()
        # 将等待异步结果：等待模型或异步工具完成调用保存到 `response`。
        response = await model.ainvoke([
            # 构造模型使用的系统指令。
            SystemMessage(
                # 传入正文：本行定义的文本。
                content=(
                    # 本行定义的文本。
                    "你负责压缩 Agent 对话历史。保留目标、约束、关键事实、已完成工作、"
                    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
                    "关键决策和下一步。不要编造，不要遗漏仍影响后续工作的约束。"
                # 结束当前参数列表或数据容器，回到外层表达式。
                )
            # 结束当前参数列表或数据容器，回到外层表达式。
            ),
            # 传入正文：从`transcript`取`:24000`。
            HumanMessage(content=transcript[:24000]),
        # 结束当前参数列表或数据容器，回到外层表达式。
        ])
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # 捕获 `Exception`，按此分支处理。
    except Exception as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(
            # 传入`status_code`：`502`。
            status_code=502,
            # 传入`detail`：将变量插入模板生成文本。
            detail=f"生成摘要失败：{type(exc).__name__}: {exc}",
        # `exc`。
        ) from exc

    # 将调用 `_content_text`保存到 `summary`。
    summary = _content_text(response.content)
    # 将追加带保留边界的压缩记录保存到 `entry`。
    entry = session.append_compaction(
        # 传入摘要：摘要。
        summary=summary,
        # 传入压缩后首条保留记录的标识：压缩后首条保留记录的标识。
        first_kept_entry_id=first_kept_entry_id,
        # 传入`tokens_before`：调用 `max`。
        tokens_before=max(1, len(transcript) // 4),
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 向调用方返回按下列键值组装字典。
    return {
        # 在当前字典中设置`compaction_entry_id`：从历史记录取标识。
        "compaction_entry_id": entry["id"],
        # 在当前字典中设置摘要：摘要。
        "summary": summary,
        # 在当前字典中设置压缩后首条保留记录的标识：压缩后首条保留记录的标识。
        "first_kept_entry_id": first_kept_entry_id,
        # 在当前字典中设置会话：调用 `describe`。
        "session": session.describe(),
    # 结束当前参数列表或数据容器，回到外层表达式。
    }
