# 将启动、审批、恢复和查询请求交给 Agnes 宿主。
"""FastAPI endpoints for the Agnes Harness architecture learning demo."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 从 `functools` 导入 `lru_cache`。
from functools import lru_cache

# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `.runtime` 导入 `AgnesHost`。
from .runtime import AgnesHost

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(prefix="/api/v1/agnes", tags=["Agnes Harness 学习 Demo"])


# 声明 `RunRequest`，为 FastAPI 校验数据并生成文档结构。
class RunRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(
        # 传入缺省时使用的值：文本 `分析示例店铺本周销售额下降的原因，整理证据和建议，并生成一份待审核报告。`。
        default="分析示例店铺本周销售额下降的原因，整理证据和建议，并生成一份待审核报告。",
        # 传入最小长度：`1`。
        min_length=1,
        # 传入最大长度：`2000`。
        max_length=2000,
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 声明 `ApprovalRequest`，为 FastAPI 校验数据并生成文档结构。
class ApprovalRequest(BaseModel):
    # 声明批准的类型。
    approve: bool


# 缓存装配后的对象，后续请求可以复用此实例。
@lru_cache(maxsize=1)
# 定义函数 `get_host`。
def get_host() -> AgnesHost:
    # 向调用方返回调用 `AgnesHost`。
    return AgnesHost()


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/run", summary="启动 Agnes Workflow Loop")
# 定义异步函数 `run_demo`。
async def run_demo(req: RunRequest) -> dict:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回等待异步结果：调用 `start`。
        return await get_host().core.start(req.query)
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/runs/{run_id}/approve", summary="审批精确绑定的写工具调用")
# 定义异步函数 `approve_run`。
async def approve_run(run_id: str, req: ApprovalRequest) -> dict:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回等待异步结果：调用 `approve`。
        return await get_host().core.approve(run_id, req.approve)
    # 捕获 `KeyError`，按此分支处理。
    except KeyError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/runs/{run_id}/resume", summary="从持久化 Checkpoint 恢复 Run")
# 定义异步函数 `resume_run`。
async def resume_run(run_id: str) -> dict:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回等待异步结果：调用 `resume`。
        return await get_host().core.resume(run_id)
    # 捕获 `KeyError`，按此分支处理。
    except KeyError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 将下方处理函数登记到 FastAPI 路由。
@router.get("/runs/{run_id}", summary="查看 Run 状态、Checkpoint 与事件轨迹")
# 定义函数 `get_run`。
def get_run(run_id: str) -> dict:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回调用 `get_run`。
        return get_host().core.get_run(run_id)
    # 捕获 `KeyError`，按此分支处理。
    except KeyError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
