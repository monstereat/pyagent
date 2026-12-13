# 先查 plugins 看哪些能力已经装好，再用 run 触发一次需要审批的报告写入。
"""FastAPI endpoints for the DeepSeek Harness architecture demo."""

# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 获取装配好的插件和服务，多个接口可以使用同一套运行环境。
from .runtime import get_runtime

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(
    prefix="/api/v1/deepseek-harness",
    tags=["DeepSeek Harness 学习 Demo"],
)


# 开始一次新会话需要一段用户问题。
class RunRequest(BaseModel):
    # 默认问题会演示读取资料和申请写入报告。
    query: str = Field(
        default="分析本周销售额下降的原因，并生成一份报告。",
        min_length=1,
        max_length=2000,
    )


# 对会话中尚未完成的工具调用作决定。
class ApprovalRequest(BaseModel):
    # true 让工具继续，false 交回拒绝结果。
    approve: bool
    # 默认同意当前调用一次，后续请求要重新核对编号。
    level: str = Field(default="allowed-once")


# 向指定会话补充一条指令。
class SteerRequest(BaseModel):
    # 实验时显式填写非空内容，便于在事件里找到这次追加。
    content: str = Field(default="", min_length=1, max_length=2000)


# 在 Swagger 里用 POST /run 进入下面的实验。
@router.post("/run", summary="启动插件化 Agent Loop Demo")
# 接口只收问题，如何推进任务由 agents 服务决定。
async def run_demo(req: RunRequest) -> dict:
    # 运行到需要人审批或已有最终答复时返回。
    return await get_runtime().service("agents").run(req.query)


# 在 Swagger 里用 POST /runs/{session_id}/approval 进入下面的实验。
@router.post("/runs/{session_id}/approval", summary="审批一次具体的工具调用并恢复")
# 给当前等待的工具调用提交审批决定。
async def approve_tool(
    session_id: str, req: ApprovalRequest
) -> dict:
    # 审批前需要找回会话并确认确实有待办。
    try:
        # 把会话编号、是否同意和授权范围一起交给服务。
        return await get_runtime().service("agents").approve(
            session_id, req.approve, req.level
        )
    # 本地找不到这段会话的历史文件。
    except FileNotFoundError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# 在 Swagger 里用 POST /runs/{session_id}/steer 进入下面的实验。
@router.post("/runs/{session_id}/steer", summary="向运行中的 Agent 投递 steering 输入")
# 把新要求送到原会话的输入队列。
async def steer_tool(session_id: str, req: SteerRequest) -> dict:
    # 旧会话可能不存在或编号不正确。
    try:
        # 重新驱动循环，尚未解决的工具调用优先于新输入。
        return await get_runtime().service("agents").steer(session_id, req.content)
    # 本地找不到这段会话的历史文件。
    except FileNotFoundError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 当前状态不能执行这个动作，返回具体冲突原因。
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# 在 Swagger 里用 GET /runs/{session_id} 进入下面的实验。
@router.get("/runs/{session_id}", summary="查看 Session 事件日志和上下文投影")
# 查看历史事件以及从中挑出的模型消息。
def inspect_run(session_id: str) -> dict:
    # 查记录时不需要重新启动任务。
    try:
        # 只读取已有内容，不向模型追加问题。
        return get_runtime().service("agents").inspect(session_id)
    # 本地找不到这段会话的历史文件。
    except FileNotFoundError as exc:
        # 返回未找到，提醒调用者检查路径里的编号。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 参数格式或当前进度不满足这一步的要求。
    except ValueError as exc:
        # 请求参数有误，把原因返回给调用者核对。
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# 在 Swagger 里用 GET /plugins 进入下面的实验。
@router.get("/plugins", summary="查看当前装配的插件与服务")
# 列出本机这次实际装配成功的能力。
def list_plugins() -> dict:
    # 从根环境查看插件和服务注册结果。
    context = get_runtime().context
    # 分开展示安装者、可用服务名和支持的事件处理方式。
    return {
        "plugins": context.plugin_names,
        "services": context.service_keys,
        "event_modes": ["emit", "waterfall", "parallel", "serial", "bail"],
        "note": "这是 Cordis 插件与服务依赖的 Python 教学简化版。",
    }
