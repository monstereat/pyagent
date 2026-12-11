"""FastAPI routes for the Pi-inspired Agent Harness learning demo."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model
from .extensions import DemoAuditExtension, ExtensionRegistry
from .resources import build_system_prompt
from .runtime import PiAgentRuntime
from .session import SessionStore
from .tools import build_tools

router = APIRouter(prefix="/api/v1/pi", tags=["Pi Harness 学习 Demo"])


class PiRunRequest(BaseModel):
    query: str = Field(
        default=(
            "先读取 skills/pi-core/SKILL.md，再查询 agent-loop 和 session-tree 知识卡。"
            "把 Pi 的核心请求链路总结到 workspace/pi-summary.md，最后读回文件并总结。"
        ),
        min_length=1,
        max_length=3000,
    )
    session_id: str | None = None
    max_turns: int = Field(default=6, ge=1, le=12)


class PiBranchRequest(BaseModel):
    entry_id: str = Field(min_length=1, max_length=80)


class PiRunResponse(BaseModel):
    session_id: str
    reply: str
    events: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]
    extension_audit: dict[str, Any]
    session: dict[str, Any]


class CompactRequest(BaseModel):
    keep_latest_user_turn: bool = True


def _open_existing_session(session_id: str) -> SessionStore:
    if not SessionStore.exists(session_id):
        raise HTTPException(status_code=404, detail="Session 不存在")
    try:
        return SessionStore(session_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(item.get("text", ""))
            for item in content
            if isinstance(item, dict) and item.get("type") == "text"
        )
    return str(content)


@router.post("/run", response_model=PiRunResponse, summary="运行 Pi Agent Loop Demo")
async def run_demo(req: PiRunRequest) -> PiRunResponse:
    try:
        session = SessionStore(req.session_id)
        model = get_deepseek_model()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    audit = DemoAuditExtension()
    extensions = ExtensionRegistry([audit])
    runtime = PiAgentRuntime(
        model=model,
        session=session,
        tools=build_tools(),
        system_prompt=build_system_prompt(),
        extensions=extensions,
        max_turns=req.max_turns,
    )
    try:
        result = await runtime.run(req.query)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Pi Demo 执行失败：{type(exc).__name__}: {exc}",
        ) from exc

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


@router.get("/sessions/{session_id}", summary="查看 Session JSONL 树与当前分支")
def get_session(session_id: str) -> dict[str, Any]:
    return _open_existing_session(session_id).describe()


@router.post("/sessions/{session_id}/branch", summary="从历史 entry 创建新分支")
def branch_session(session_id: str, req: PiBranchRequest) -> dict[str, Any]:
    session = _open_existing_session(session_id)
    try:
        session.branch(req.entry_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return session.describe()


@router.post("/sessions/{session_id}/compact", summary="摘要旧历史并保留最近一轮")
async def compact_session(
    session_id: str,
    _: CompactRequest,
) -> dict[str, Any]:
    session = _open_existing_session(session_id)
    branch = session.get_branch()
    user_entries = [
        entry for entry in branch
        if entry.get("type") == "message"
        and entry.get("message", {}).get("role") == "user"
    ]
    if len(user_entries) < 2:
        raise HTTPException(
            status_code=409,
            detail="至少需要两轮用户消息，才能压缩较早的历史",
        )

    first_kept_entry_id = user_entries[-1]["id"]
    cut_index = next(
        index for index, entry in enumerate(branch)
        if entry.get("id") == first_kept_entry_id
    )
    old_entries = branch[:cut_index]
    transcript = session.format_entries(old_entries)
    if not transcript.strip():
        raise HTTPException(status_code=409, detail="没有可压缩的旧历史")

    try:
        model = get_deepseek_model()
        response = await model.ainvoke([
            SystemMessage(
                content=(
                    "你负责压缩 Agent 对话历史。保留目标、约束、关键事实、已完成工作、"
                    "关键决策和下一步。不要编造，不要遗漏仍影响后续工作的约束。"
                )
            ),
            HumanMessage(content=transcript[:24000]),
        ])
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=f"生成摘要失败：{type(exc).__name__}: {exc}",
        ) from exc

    summary = _content_text(response.content)
    entry = session.append_compaction(
        summary=summary,
        first_kept_entry_id=first_kept_entry_id,
        tokens_before=max(1, len(transcript) // 4),
    )
    return {
        "compaction_entry_id": entry["id"],
        "summary": summary,
        "first_kept_entry_id": first_kept_entry_id,
        "session": session.describe(),
    }
