"""这几个接口围绕同一份报告。先跑 /run，后面的请求都用它返回的 run_id。"""
from __future__ import annotations

from functools import lru_cache

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from .runtime import AgnesHost

router = APIRouter(prefix="/api/v1/agnes", tags=["Agnes Harness 学习 Demo"])


# 模型根据问题组织文字，程序负责决定先查资料还是先发布。
class RunRequest(BaseModel):
    query: str = Field(
        default="分析示例店铺本周销售额下降的原因，整理证据和建议，并生成一份待审核报告。",
        min_length=1,
        max_length=2000,
    )


# 默认只同意当前这一次发布。
class ApprovalRequest(BaseModel):
    approve: bool
    grant: str = Field(default="allowed-once")


@lru_cache(maxsize=1)
# 多次请求共用同一套工具。每份报告各自的进度保存在数据库里。
def get_host() -> AgnesHost:
    return AgnesHost()


@router.post(
    "/run",
    summary="写一份销售报告，哪些步骤由程序决定，哪步交给 AI？",
    description=(
        "看懂固定工作流怎样安排取数据、写草稿和发布的先后顺序。\n\n"
        "看 `state.index` 是否为 2，再对照 `state.data.draft` 和 `state.pending_tool_call.args.content`。草稿已经写好，文件还没发布。\n\n"
        "源码入口 `runtime.py → AgnesWorkflowLoop.step`。"
    ),
)
# 为什么报告已经写好了，却还没保存成文件？看 state.data.draft 里的草稿，再看 state.index。
# 走到第 2 步，程序会先把准备发布的内容留好，等你审核。具体步骤见 AgnesWorkflowLoop.step。
async def run_demo(req: RunRequest) -> dict:
    try:
        return await get_host().core.start(req.query)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/runs/{run_id}/approve",
    summary="点同意后，程序怎么确保写的是刚才那份草稿？",
    description=(
        "追踪一次发布请求，看看批准、写文件和记下结果分别发生在哪里。\n\n"
        "按同一个 `invocation_id` 找 `approval_decided`、`effect_intent` 和 `effect_settled`。批准后核对 `state.data.published.path`，拒绝时看 `cancelled`。\n\n"
        "源码入口 `tools.py → ToolRuntimeExecution.dispatch`。"
    ),
)
# 同意时从发布这一步继续，沿用你刚刚看过的草稿。拒绝时任务就此结束。
# 可以对比前后两次返回的 draft，确认模型没有重新写一份。
async def approve_run(run_id: str, req: ApprovalRequest) -> dict:
    try:
        return await get_host().core.approve(run_id, req.approve, req.grant)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 这里问的是文件实际上有没有写成。先查清事实，再回答 happened。
class ReconcileRequest(BaseModel):
    happened: bool


@router.post(
    "/runs/{run_id}/reconcile",
    summary="文件可能已经写好了，程序报错后还要再写一次吗？",
    description=(
        "理解为什么写文件报错后，有时要先查文件，不能马上重试。\n\n"
        "只在 `waiting_reconciliation` 时核实原文件。`happened` 填实际发生的事实，别用它表示同意。正常发布完成后无需调用。\n\n"
        "源码入口 `runtime.py → AgnesCore.reconcile`。"
    ),
)
# 如果文件已经写好，程序却没收到成功回执，直接重试可能会写两次。
# 确认写过就跳过写入继续收尾，确认没写过就取消这次任务。
async def reconcile_run(run_id: str, req: ReconcileRequest) -> dict:
    try:
        return await get_host().core.reconcile(run_id, req.happened)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post(
    "/runs/{run_id}/resume",
    summary="写草稿时出错了，怎么从这一步继续？",
    description=(
        "理解恢复任务为什么既能省掉已完成的步骤，又不能替用户同意写入。\n\n"
        "先在等待审批时试一次，预期 409。若起草失败，排除原因后用同一 `run_id` 恢复，检查是否沿用原来的 `evidence`。\n\n"
        "源码入口 `runtime.py → AgnesCore.resume`。"
    ),
)
# 例如写草稿时网络断了，恢复后从上次保存的步骤接着做。
# 如果卡在人工审批，重复请求这个接口也不能代替同意。
async def resume_run(run_id: str) -> dict:
    try:
        return await get_host().core.resume(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get(
    "/runs/{run_id}",
    summary="服务重新打开后，怎么知道报告写到哪一步了？",
    description=(
        "弄懂为什么知道发生过什么，还需要知道从哪一步接着做。\n\n"
        "从 `events` 末尾往前找带 `payload.state` 的记录，对照顶层 `state.index`。`integrity_ok` 只检查记录能否前后对上。\n\n"
        "源码入口 `store.py → RunStore.get_run`。"
    ),
)
# 只查进度，不让工作流往下走。先看 status，再用 events 找出最后成功的一步。
def get_run(run_id: str) -> dict:
    try:
        return get_host().core.get_run(run_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
