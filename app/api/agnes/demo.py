"""FastAPI endpoints for the Agnes Harness architecture learning demo."""
from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .runtime import AgnesHost

router = APIRouter(prefix="/api/v1/agnes", tags=["Agnes Harness 学习 Demo"])


class RunRequest(BaseModel):
    query: str = Field(
        default="分析示例店铺本周销售额下降的原因，整理证据和建议，并生成一份待审核报告。",
        min_length=1,
        max_length=2000,
    )


class ApprovalRequest(BaseModel):
    approve: bool


@lru_cache(maxsize=1)
def get_host() -> AgnesHost:
    return AgnesHost()


@router.post("/run", summary="启动 Agnes Workflow Loop")
async def run_demo(req: RunRequest) -> dict:
    try:
        return await get_host().core.start(req.query)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/runs/{run_id}/approve", summary="审批精确绑定的写工具调用")
async def approve_run(run_id: str, req: ApprovalRequest) -> dict:
    try:
        return await get_host().core.approve(run_id, req.approve)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/runs/{run_id}/resume", summary="从持久化 Checkpoint 恢复 Run")
async def resume_run(run_id: str) -> dict:
    try:
        return await get_host().core.resume(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/runs/{run_id}", summary="查看 Run 状态、Checkpoint 与事件轨迹")
def get_run(run_id: str) -> dict:
    try:
        return get_host().core.get_run(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
