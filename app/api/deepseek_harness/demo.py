"""FastAPI endpoints for the DeepSeek Harness architecture demo."""

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .runtime import get_runtime

router = APIRouter(
    prefix="/api/v1/deepseek-harness",
    tags=["DeepSeek Harness 学习 Demo"],
)


class RunRequest(BaseModel):
    query: str = Field(
        default="分析本周销售额下降的原因，并生成一份报告。",
        min_length=1,
        max_length=2000,
    )


class ApprovalRequest(BaseModel):
    approve: bool


@router.post("/run", summary="启动插件化 Agent Loop Demo")
async def run_demo(req: RunRequest) -> dict:
    return await get_runtime().service("agents").run(req.query)


@router.post("/runs/{session_id}/approval", summary="审批一次具体的工具调用并恢复")
async def approve_tool(
    session_id: str, req: ApprovalRequest
) -> dict:
    try:
        return await get_runtime().service("agents").approve(
            session_id, req.approve
        )
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/runs/{session_id}", summary="查看 Session 事件日志和上下文投影")
def inspect_run(session_id: str) -> dict:
    try:
        return get_runtime().service("agents").inspect(session_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/plugins", summary="查看当前装配的插件与服务")
def list_plugins() -> dict:
    context = get_runtime().context
    return {
        "plugins": context.plugin_names,
        "services": context.service_keys,
        "event_modes": ["emit", "waterfall"],
        "note": "这是 Cordis 插件与服务依赖的 Python 教学简化版。",
    }
