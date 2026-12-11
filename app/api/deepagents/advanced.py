"""Focused DeepAgents examples: skills, memory, approval and persistence."""

import sqlite3
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from deepagents import create_deep_agent
from deepagents.backends import CompositeBackend, FilesystemBackend
from deepagents.middleware.filesystem import FilesystemPermission
from fastapi import APIRouter, HTTPException
from langchain.agents.structured_output import ToolStrategy
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model

router = APIRouter(tags=["DeepAgents 学习 Demo"])
ROOT = Path(__file__).resolve().parents[3]
ASSETS = Path(__file__).parent / "assets"
DATA = ROOT / ".tmp" / "deepagents-demo"
FILES = DATA / "files"


class LessonResult(BaseModel):
    summary: str = Field(description="给学习者的简明结论")
    concepts: list[str] = Field(description="实际涉及的核心概念")


class AdvancedRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    thread_id: str | None = None


class ResumeRequest(BaseModel):
    thread_id: str
    approve: bool


def _backend():
    FILES.mkdir(parents=True, exist_ok=True)
    memory_file = FILES / "memory" / "AGENTS.md"
    memory_file.parent.mkdir(parents=True, exist_ok=True)
    if not memory_file.exists():
        memory_file.write_text("# 学习偏好\n暂无持久记忆。\n", encoding="utf-8")
    return CompositeBackend(
        default=FilesystemBackend(root_dir=FILES, virtual_mode=True),
        routes={"/skills/": FilesystemBackend(root_dir=ASSETS, virtual_mode=True)},
    )


@lru_cache(maxsize=1)
def _checkpointer():
    DATA.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(DATA / "checkpoints.sqlite", check_same_thread=False))


@lru_cache(maxsize=1)
def _agent():
    return create_deep_agent(
        model=get_deepseek_model(),
        backend=_backend(),
        skills=["/skills/skills/"],
        memory=["/memory/AGENTS.md"],
        permissions=[
            FilesystemPermission(operations=["write"], paths=["/protected/**"], mode="deny"),
            FilesystemPermission(operations=["write"], paths=["/notes/**"], mode="interrupt"),
        ],
        response_format=ToolStrategy(LessonResult),
        checkpointer=_checkpointer(),
        system_prompt=(
            "你是架构学习导师。需要解释设计时，先读取 explain-design 技能。"
            "持久记忆在 /memory/AGENTS.md；只有用户明确要求记住时才写入。"
            "写 /notes/ 前必须等待人工批准。最后返回结构化结论。"
        ),
    )


def _reply(result: dict, thread_id: str) -> dict:
    interrupts = result.get("__interrupt__", ())
    if interrupts:
        return {"thread_id": thread_id, "status": "approval_required", "interrupt": str(interrupts[0].value), "output": None}
    structured = result.get("structured_response")
    return {"thread_id": thread_id, "status": "completed", "interrupt": None,
            "output": structured.model_dump() if structured else None}


@router.post("/advanced/start", summary="技能、记忆、结构化输出与持久化断点")
def start(req: AdvancedRequest):
    thread_id = req.thread_id or str(uuid4())
    try:
        result = _agent().invoke(
            {"messages": [{"role": "user", "content": req.query}]},
            config={"configurable": {"thread_id": thread_id}, "recursion_limit": 80},
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return _reply(result, thread_id)


@router.post("/advanced/resume", summary="批准或拒绝文件写入后恢复执行")
def resume(req: ResumeRequest):
    config = {"configurable": {"thread_id": req.thread_id}, "recursion_limit": 80}
    snapshot = _agent().get_state(config)
    if not snapshot.tasks or not any(task.interrupts for task in snapshot.tasks):
        raise HTTPException(status_code=409, detail="该 thread_id 没有待审批操作")
    decision = {"type": "approve" if req.approve else "reject"}
    result = _agent().invoke(Command(resume={"decisions": [decision]}), config=config)
    return _reply(result, req.thread_id)
