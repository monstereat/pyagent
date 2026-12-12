# 展示自定义 Docker 工具、固定宿主命令和已部署的异步子 Agent。
"""Isolated command execution and deployed asynchronous subagent examples."""

# 导入 `os`，供本模块调用。
import os
# 导入 `subprocess`，供本模块调用。
import subprocess

# 从 `deepagents` 导入 `create_deep_agent`。
from deepagents import create_deep_agent
# 从 `deepagents.backends` 导入 `LocalShellBackend`。
from deepagents.backends import LocalShellBackend
# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `langchain_core.tools` 导入 `tool`。
from langchain_core.tools import tool
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(tags=["DeepAgents 学习 Demo"])
# 将文本 `postgres:16-alpine`保存到 `SANDBOX_IMAGE`。
SANDBOX_IMAGE = "postgres:16-alpine"


# 将普通函数注册为可由模型调用的工具。
@tool
# 定义函数 `sandbox_execute`。
def sandbox_execute(command: str) -> str:
    # 文档字符串，说明当前类或函数的职责。
    """在无网络、只读、无宿主目录挂载的临时 Docker 容器中执行 shell 命令。"""
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 将调用 `run`保存到 `result`。
        result = subprocess.run(
            # 构造列表。
            ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
             # 文本 `--cap-drop=ALL`。
             "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
             # 文本 `--memory=128m`。
             "--memory=128m", "--cpus=0.5", "--user=65534:65534",
             # 文本 `--entrypoint=/bin/sh`。
             "--entrypoint=/bin/sh", SANDBOX_IMAGE, "-lc", command],
            # 传入`capture_output`：`True`。
            capture_output=True, text=True, timeout=20, check=False,
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
    # 捕获 `(FileNotFoundError, subprocess.TimeoutExpired)`，按此分支处理。
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        # 向调用方返回将变量插入模板生成文本。
        return f"沙箱不可用：{type(exc).__name__}"
    # 向调用方返回将变量插入模板生成文本。
    return f"exit_code={result.returncode}\n{(result.stdout + result.stderr)[:4000]}"


# 声明 `ExecuteRequest`，为 FastAPI 校验数据并生成文档结构。
class ExecuteRequest(BaseModel):
    # 声明命令的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    command: str = Field(default="printf 'sandbox-ok\\n'", min_length=1, max_length=500)


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/sandbox/run", summary="Docker 隔离执行工具")
# 定义函数 `run_sandbox`。
def run_sandbox(req: ExecuteRequest):
    # 向调用方返回按下列键值组装字典。
    return {"result": sandbox_execute.invoke({"command": req.command})}


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/local-execute/run", summary="官方后端 execute 路径（宿主机，无沙箱）")
# 定义函数 `run_local_execute`，执行一条写死的宿主机命令以演示官方接口。
def run_local_execute():
    # LocalShellBackend implements SandboxBackendProtocol.execute, but runs on
    # the host with full host permissions. Never forward user/model commands.
    # The Docker tool above is isolated; this fixed command only teaches the API.
    # 将调用 `LocalShellBackend`保存到 `backend`。
    backend = LocalShellBackend(timeout=5, inherit_env=False)
    # 将执行指定的数据库语句或工具逻辑保存到 `result`。
    result = backend.execute("printf 'local-execute-ok\\n'", timeout=5)
    # 向调用方返回按下列键值组装字典。
    return {"exit_code": result.exit_code, "output": result.output,
            # 在当前字典中设置`warning`：文本 `LocalShellBackend 在宿主机执行，没有沙箱隔离`。
            "warning": "LocalShellBackend 在宿主机执行，没有沙箱隔离"}


# 声明 `AsyncRequest`，为 FastAPI 校验数据并生成文档结构。
class AsyncRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(min_length=1, max_length=2000)


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/async-subagent/run", summary="调用已部署的异步子 Agent")
# 定义异步函数 `run_async_subagent`。
async def run_async_subagent(req: AsyncRequest):
    # 将查询运行环境中的可选配置保存到 `graph_id`。
    graph_id = os.getenv("DEEPAGENTS_ASYNC_GRAPH_ID")
    # 将查询运行环境中的可选配置保存到 `url`。
    url = os.getenv("DEEPAGENTS_ASYNC_URL")
    # 只有满足 `not graph_id or not url` 才进入此分支。
    if not graph_id or not url:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail="需配置已部署图的 DEEPAGENTS_ASYNC_GRAPH_ID 和 DEEPAGENTS_ASYNC_URL")
    # 将把模型、工具与中间件装配为可执行的图保存到 `agent`。
    agent = create_deep_agent(
        # 传入模型：取得项目配置的 DeepSeek 模型对象。
        model=get_deepseek_model(),
        # 传入子 Agent 配置：构造列表。
        subagents=[{"name": "background-researcher", "description": "异步执行独立研究任务",
                    # 在当前字典中设置`graph_id`：`graph_id`。
                    "graph_id": graph_id, "url": url}],
        # 传入系统提示词：文本 `需要独立研究时调用异步子 Agent；说明任务已提交还是已完成。`。
        system_prompt="需要独立研究时调用异步子 Agent；说明任务已提交还是已完成。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 将等待异步结果：等待模型或异步工具完成调用保存到 `result`。
    result = await agent.ainvoke({"messages": [{"role": "user", "content": req.query}]})
    # 向调用方返回按下列键值组装字典。
    return {"reply": str(result["messages"][-1].content)}
