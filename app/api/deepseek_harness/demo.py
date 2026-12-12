# 将 HTTP 请求转给 Harness 暴露的 Agent 服务。
"""FastAPI endpoints for the DeepSeek Harness architecture demo."""

# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `.runtime` 导入 `get_runtime`。
from .runtime import get_runtime

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(
    # 传入`prefix`：文本 `/api/v1/deepseek-harness`。
    prefix="/api/v1/deepseek-harness",
    # 传入`tags`：构造列表。
    tags=["DeepSeek Harness 学习 Demo"],
# 结束当前参数列表或数据容器，回到外层表达式。
)


# 声明 `RunRequest`，为 FastAPI 校验数据并生成文档结构。
class RunRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(
        # 传入缺省时使用的值：文本 `分析本周销售额下降的原因，并生成一份报告。`。
        default="分析本周销售额下降的原因，并生成一份报告。",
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


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/run", summary="启动插件化 Agent Loop Demo")
# 定义异步函数 `run_demo`。
async def run_demo(req: RunRequest) -> dict:
    # 向调用方返回等待异步结果：调用 `run`。
    return await get_runtime().service("agents").run(req.query)


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/runs/{session_id}/approval", summary="审批一次具体的工具调用并恢复")
# 定义异步函数 `approve_tool`。
async def approve_tool(
    # 声明参数会话标识及其预期类型。
    session_id: str, req: ApprovalRequest
# `dict`。
) -> dict:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回等待异步结果：调用 `approve`。
        return await get_runtime().service("agents").approve(
            # 会话标识。
            session_id, req.approve
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
    # 捕获 `FileNotFoundError`，按此分支处理。
    except FileNotFoundError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=409, detail=str(exc)) from exc


# 将下方处理函数登记到 FastAPI 路由。
@router.get("/runs/{session_id}", summary="查看 Session 事件日志和上下文投影")
# 定义函数 `inspect_run`。
def inspect_run(session_id: str) -> dict:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 向调用方返回调用 `inspect`。
        return get_runtime().service("agents").inspect(session_id)
    # 捕获 `FileNotFoundError`，按此分支处理。
    except FileNotFoundError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=404, detail="Session 不存在") from exc
    # 捕获 `ValueError`，按此分支处理。
    except ValueError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# 将下方处理函数登记到 FastAPI 路由。
@router.get("/plugins", summary="查看当前装配的插件与服务")
# 定义函数 `list_plugins`。
def list_plugins() -> dict:
    # 将调用 `get_runtime`的上下文保存到 `context`。
    context = get_runtime().context
    # 向调用方返回按下列键值组装字典。
    return {
        # 在当前字典中设置插件列表：上下文的`plugin_names`。
        "plugins": context.plugin_names,
        # 在当前字典中设置`services`：上下文的`service_keys`。
        "services": context.service_keys,
        # 在当前字典中设置`event_modes`：构造列表。
        "event_modes": ["emit", "waterfall"],
        # 在当前字典中设置笔记：文本 `这是 Cordis 插件与服务依赖的 Python 教学简化版。`。
        "note": "这是 Cordis 插件与服务依赖的 Python 教学简化版。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    }
