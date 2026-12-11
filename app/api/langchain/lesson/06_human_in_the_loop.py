"""Persisted human approval example; SQL execution is intentionally simulated."""

import sqlite3
from functools import lru_cache
from pathlib import Path
from typing import Literal, TypedDict
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field

# 创建当前模块的 FastAPI 路由实例
router = APIRouter(prefix="/lesson/hitl", tags=["06-人机协同断点"])
DATA = Path(__file__).resolve().parents[4] / ".tmp" / "lesson-hitl"

# 1. 定义图状态
class ApprovalState(TypedDict):
    sql_command: str
    decision: Literal["approve", "reject"]
    status: str

# 2. 审批节点只负责暂停；恢复后再进入执行或拒绝节点
def request_approval(state: ApprovalState) -> dict:
    decision = interrupt({
        "warning": "请核对 SQL 内容，确认是否批准这项模拟操作。",
        "sql": state["sql_command"],
        "simulation": True,
    })
    if decision not in ("approve", "reject"):
        raise ValueError("审批决定必须是 approve 或 reject")
    return {"decision": decision}


def route_decision(state: ApprovalState) -> str:
    return "execute_sql" if state["decision"] == "approve" else "reject_sql"


def execute_sql(state: ApprovalState) -> dict:
    return {"status": f"已批准：模拟执行 {state['sql_command']}；未连接数据库。"}


def reject_sql(state: ApprovalState) -> dict:
    return {"status": "已拒绝：未执行 SQL。"}

# 3. 构建并编译图（必须传入 checkpointer 才能保存断点现场）
builder = StateGraph(ApprovalState)  # 创建图构建器
builder.add_node("request_approval", request_approval)
builder.add_node("execute_sql", execute_sql)
builder.add_node("reject_sql", reject_sql)
builder.add_edge(START, "request_approval")
builder.add_conditional_edges("request_approval", route_decision)
builder.add_edge("execute_sql", END)
builder.add_edge("reject_sql", END)


@lru_cache(maxsize=1)
def get_graph():
    DATA.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DATA / "checkpoints.sqlite", check_same_thread=False)
    return builder.compile(checkpointer=SqliteSaver(connection))

# 4. 定义接口请求参数模型（触发任务 & 人工审批恢复）
class StartHitlRequest(BaseModel):
    sql_command: str = Field(
        default="DELETE FROM users WHERE inactive_days > 365;",
        min_length=1,
        max_length=2000,
        description="待审批的 SQL；本示例不会连接数据库执行",
    )

class ResumeHitlRequest(BaseModel):
    thread_id: str = Field(min_length=1)
    decision: Literal["approve", "reject"]

# 5. FastAPI 测试路由 1：启动任务并在高危操作处挂起
@router.post("/start", summary="提交模拟 SQL 并等待人工审批")
def start_hitl(req: StartHitlRequest):
    thread_id = str(uuid4())
    config = {"configurable": {"thread_id": thread_id}}
    result = get_graph().invoke({"sql_command": req.sql_command}, config=config)
    interrupts = result.get("__interrupt__", ())
    return {
        "thread_id": thread_id,
        "status": "approval_required" if interrupts else "completed",
        "approval_request": interrupts[0].value if interrupts else None,
    }

# 6. FastAPI 测试路由 2：人工确认后携带相同 thread_id 恢复执行
@router.post("/resume", summary="批准或拒绝待审批的模拟 SQL")
def resume_hitl(req: ResumeHitlRequest):
    config = {"configurable": {"thread_id": req.thread_id}}
    graph = get_graph()
    snapshot = graph.get_state(config)
    if not snapshot.tasks or not any(task.interrupts for task in snapshot.tasks):
        raise HTTPException(status_code=409, detail="该 thread_id 没有待审批操作")
    result = graph.invoke(Command(resume=req.decision), config=config)
    return {
        "thread_id": req.thread_id,
        "decision": result["decision"],
        "status": result["status"],
        "simulated": True,
    }

# 7. 本地命令行直接运行测试
if __name__ == "__main__":
    pending = start_hitl(StartHitlRequest())
    print(pending)
    print(resume_hitl(ResumeHitlRequest(thread_id=pending["thread_id"], decision="approve")))
