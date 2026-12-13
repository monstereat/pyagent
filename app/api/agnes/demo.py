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


@router.post(
    "/run",
    summary="写一份销售报告，哪些步骤由程序决定，哪步交给 AI？",
    description=(
        "看懂固定工作流怎样安排取数据、写草稿和发布的先后顺序。\n\n"
        "看 `state.index` 是否为 2，再对照 `state.data.draft` 和 `state.pending_tool_call.args.content`。草稿已经写好，文件还没发布。\n\n"
        "源码入口 `runtime.py → AgnesWorkflowLoop.step`。"
    ),
)
# 学习怎样把一件大事拆成固定步骤，并让 AI 只负责其中一步。
# 看 runtime.py 的 AgnesWorkflowLoop.step。程序先取销售数据，再让模型写草稿，最后等待人决定是否保存。
# 每做完一步就记下下一步的 index。看到 2 表示草稿已有了，接下来该处理发布。
async def run_demo(req: RunRequest) -> dict:
    # 先检查任务能否正常启动。
    try:
        # 等待工作流生成草稿并返回当前状态。
        return await get_host().core.start(req.query)
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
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
# 学习怎样让你批准的那份草稿原样写入文件，避免 AI 临时再写一版。
# 程序拿出暂停前保存的正文和 invocation_id，按这次调用的编号记下决定。拒绝就取消，不会去写文件。
# 同意后看 tools.py 的 dispatch。先查这次操作有没有做过，再核对许可，最后才执行写入并保存结果。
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


@router.post(
    "/runs/{run_id}/reconcile",
    summary="文件可能已经写好了，程序报错后还要再写一次吗？",
    description=(
        "理解为什么写文件报错后，有时要先查文件，不能马上重试。\n\n"
        "只在 `waiting_reconciliation` 时核实原文件。`happened` 填实际发生的事实，别用它表示同意。正常发布完成后无需调用。\n\n"
        "源码入口 `runtime.py → AgnesCore.reconcile`。"
    ),
)
# 学习为什么写文件报错时不能直接再写一次。
# 假设报告已写到磁盘，保存成功记录时却出错了。程序只知道结果不明，于是记下 unknown，等人查文件。
# happened 表示查到的事实。确认写过就跳到最后检查，确认没写就取消。这里不会再执行一次写入。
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


@router.post(
    "/runs/{run_id}/resume",
    summary="写草稿时出错了，怎么从这一步继续？",
    description=(
        "理解恢复任务为什么既能省掉已完成的步骤，又不能替用户同意写入。\n\n"
        "先在等待审批时试一次，预期 409。若起草失败，排除原因后用同一 `run_id` 恢复，检查是否沿用原来的 `evidence`。\n\n"
        "源码入口 `runtime.py → AgnesCore.resume`。"
    ),
)
# 学习任务中途出错时，怎样从失败的步骤继续。
# 比如销售数据已经查完，但模型起草失败。AgnesCore.advance 读到 index 为 1 就沿用已有证据，再试一次起草。
# 恢复只能使用已经保存的决定。若还在等你同意，程序会返回 409，提醒你先去审批。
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


@router.get(
    "/runs/{run_id}",
    summary="服务重新打开后，怎么知道报告写到哪一步了？",
    description=(
        "弄懂为什么知道发生过什么，还需要知道从哪一步接着做。\n\n"
        "从 `events` 末尾往前找带 `payload.state` 的记录，对照顶层 `state.index`。`integrity_ok` 只检查记录能否前后对上。\n\n"
        "源码入口 `store.py → RunStore.get_run`。"
    ),
)
# 学习服务重启后，怎样靠保存下来的记录找回进度。
# 普通事件只记发生了什么，检查点还带着下一步编号和已经写好的草稿。两者都存在 SQLite 里。
# 看 store.py 的 RunStore.get_run。它从前往后读事件，最后一条带完整 state 的记录决定从哪里继续。
def get_run(run_id: str) -> dict:
    # 可能查不到本次任务，需给调用者明确反馈。
    try:
        # 读取进度和校验结果，不会重新触发工作流。
        return get_host().core.get_run(run_id)
    # 没有查到这个编号对应的任务或执行记录。
    except KeyError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail=str(exc)) from exc
