# 先用 run 创建报告，再拿返回的 run_id 查询。approve 表示能不能做，reconcile 表示查证做过没有，resume 表示从上次停下的地方继续。
"""FastAPI endpoints for the Agnes Harness architecture learning demo."""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 缓存创建好的对象，后续请求可以复用同一个实例。
from functools import lru_cache

# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 从同一个入口取得工作流、审批服务和进度存储。
from .runtime import AgnesHost

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(prefix="/api/v1/agnes", tags=["Agnes Harness 学习 Demo"])


# 新任务只需告诉工作流要分析什么。
class RunRequest(BaseModel):
    # 默认用销售变化举例，实际证据由本地工具提供。
    query: str = Field(
        default="分析示例店铺本周销售额下降的原因，整理证据和建议，并生成一份待审核报告。",
        min_length=1,
        max_length=2000,
    )


# 人工审批决定接下来是否允许发布报告。
class ApprovalRequest(BaseModel):
    # 同意后继续执行原调用，拒绝后结束任务。
    approve: bool
    # 默认只授权本次操作，避免无意中重复写入。
    grant: str = Field(default="allowed-once")


# 同一进程复用已经装好工具和审批服务的 Host。
@lru_cache(maxsize=1)
# 接口通过这里拿到管理任务的 Core。
def get_host() -> AgnesHost:
    # 首次访问才创建本地存储并装配工作流。
    return AgnesHost()


# 在 Swagger 里用 POST /run 进入下面的实验。
@router.post("/run", summary="启动 Agnes Workflow Loop")
# 启动一份新报告，通常会在发布前停下来等人确认。
async def run_demo(req: RunRequest) -> dict:
    # 先检查任务能否正常启动。
    try:
        # 等待工作流生成草稿并返回当前状态。
        return await get_host().core.start(req.query)
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 在 Swagger 里用 POST /runs/{run_id}/approve 进入下面的实验。
@router.post("/runs/{run_id}/approve", summary="审批精确绑定的写工具调用")
# 对指定任务当前准备好的写入操作作决定。
async def approve_run(run_id: str, req: ApprovalRequest) -> dict:
    # 先由 Core 核对这份报告是否还在等待审批。
    try:
        # 同意时内部会自动接着执行，无需额外调用 resume。
        return await get_host().core.approve(run_id, req.approve, req.grant)
    # 没有查到这个编号对应的任务或执行记录。
    except KeyError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 只有原操作结果不确定，才需要补充核实后的事实。
class ReconcileRequest(BaseModel):
    # true 表示确实发生过，false 表示确认没发生，这里不表达是否同意。
    happened: bool


# 在 Swagger 里用 POST /runs/{run_id}/reconcile 进入下面的实验。
@router.post("/runs/{run_id}/reconcile", summary="人工核对不确定的副作用结果")
# 把人工查到的执行结果交给原任务。
async def reconcile_run(run_id: str, req: ReconcileRequest) -> dict:
    # 需要确认当前确实还有一条结果未知的操作。
    try:
        # 这里只补记事实，不会再执行一次写文件。
        return await get_host().core.reconcile(run_id, req.happened)
    # 没有查到这个编号对应的任务或执行记录。
    except KeyError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 在 Swagger 里用 POST /runs/{run_id}/resume 进入下面的实验。
@router.post("/runs/{run_id}/resume", summary="从持久化 Checkpoint 恢复 Run")
# 尝试从最近保存的位置继续推进原任务。
async def resume_run(run_id: str) -> dict:
    # 任务可能已经结束，或者仍需人先作决定。
    try:
        # 不接收新的问题和审批意见，只用原编号恢复。
        return await get_host().core.resume(run_id)
    # 没有查到这个编号对应的任务或执行记录。
    except KeyError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# 在 Swagger 里用 GET /runs/{run_id} 进入下面的实验。
@router.get("/runs/{run_id}", summary="查看 Run 状态、Checkpoint 与事件轨迹")
# 根据任务编号查看最新状态和完整事件记录。
def get_run(run_id: str) -> dict:
    # 可能查不到本次任务，需给调用者明确反馈。
    try:
        # 读取进度和校验结果，不会重新触发工作流。
        return get_host().core.get_run(run_id)
    # 没有查到这个编号对应的任务或执行记录。
    except KeyError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
