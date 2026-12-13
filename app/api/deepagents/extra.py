# 比较三种执行位置。容器和本机返回命令结果，远程任务先返回查询编号。
"""Isolated command execution and deployed asynchronous subagent examples."""

# 从运行环境读取已部署的远程图地址和编号。
import os
# 运行 Docker 客户端或本机固定命令，并收集执行输出。
import subprocess

# 通过 LangGraph 客户端提交远程任务。
from langgraph_sdk import get_client

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model
# 用本项目的装配函数把模型、工具和中间件组合为可运行的 Agent。
from .harness import build_learning_agent
# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 用装饰器把普通函数公开给模型，函数参数决定模型需要填写什么。
from langchain_core.tools import tool
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field


# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(tags=["DeepAgents 学习 Demo"])
# 复用本机已有的镜像提供容器里的命令环境。
SANDBOX_IMAGE = "postgres:16-alpine"


# 允许模型通过工具名请求执行命令。
@tool
# 在临时容器中执行用户命令，结束后只带回输出。
def sandbox_execute(command: str) -> str:
    """在无网络、只读、无宿主目录挂载的临时 Docker 容器中执行 shell 命令。"""
    # 本机可能没装 Docker，命令也可能迟迟不结束。
    try:
        # 启动容器并限制资源，用输出和退出码判断执行结果。
        result = subprocess.run(
            # 退出后清理容器，禁用自动拉取和网络，容器内的文件系统只读。
            ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
             # 减少进程权限并限制可创建的进程数量。
             "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
             # 限制内存和 CPU，用普通用户身份运行。
             "--memory=128m", "--cpus=0.5", "--user=65534:65534",
             # 镜像在这里提供命令解释器，无需启动数据库服务。
             "--entrypoint=/bin/sh", SANDBOX_IMAGE, "-lc", command],
            # 最多等客户端 20 秒，非零退出码作为结果返回，便于模型看到报错。
            capture_output=True, text=True, timeout=20, check=False,
        )
    # 分别处理找不到程序和等待超时两种情况。
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        # 把异常类型告诉调用者，区分环境问题和命令输出。
        return f"沙箱不可用：{type(exc).__name__}"
    # 合并正常输出和错误信息，最多回传 4000 个字符。
    return f"exit_code={result.returncode}\n{(result.stdout + result.stderr)[:4000]}"


# 单独测试容器时只需传入一条命令。
class ExecuteRequest(BaseModel):
    # 默认打印一句话，便于确认容器能正常启动。
    command: str = Field(default="printf 'sandbox-ok\\n'", min_length=1, max_length=500)


# 在 Swagger 里用 POST /sandbox/run 进入下面的实验。
@router.post("/sandbox/run", summary="Docker 隔离执行工具")
# 跳过模型，直接验证沙箱工具。
def run_sandbox(req: ExecuteRequest):
    # 用工具约定的参数名调用，和模型选中它时走同一条路径。
    return {"result": sandbox_execute.invoke({"command": req.command})}


# 在 Swagger 里用 POST /local-execute/run 进入下面的实验。
@router.post("/local-execute/run", summary="本地固定命令（宿主机，无沙箱）")
# 对照实验直接在宿主机运行，只允许代码中预设的命令。
def run_local_execute():
    # 这里没有容器隔离，不接收外部传入的命令。
    result = subprocess.run(
        ['/usr/bin/printf', 'local-execute-ok\n'], env={}, timeout=5,
        capture_output=True, text=True, check=False,
    )
    # 同时展示执行结果和本机执行风险。
    return {"exit_code": result.returncode, "output": result.stdout,
            "warning": "固定命令在宿主机执行，没有沙箱隔离"}


# 远程委派只需要提供任务内容。
class AsyncRequest(BaseModel):
    # 限制发送给模型的任务描述长度。
    query: str = Field(min_length=1, max_length=2000)


# 在 Swagger 里用 POST /async-subagent/run 进入下面的实验。
@router.post("/async-subagent/run", summary="调用已部署的异步子 Agent")
# 演示主 Agent 如何提交任务并拿到远程编号。
async def run_async_subagent(req: AsyncRequest):
    # 选择远端运行哪个已经部署的图。
    graph_id = os.getenv("DEEPAGENTS_ASYNC_GRAPH_ID")
    # 读取接收任务的服务地址。
    url = os.getenv("DEEPAGENTS_ASYNC_URL")
    # 两个配置缺一就无法定位执行目标。
    if not graph_id or not url:
        # 尽早提示缺少的配置，避免白白调用模型。
        raise HTTPException(status_code=503, detail="需配置已部署图的 DEEPAGENTS_ASYNC_GRAPH_ID 和 DEEPAGENTS_ASYNC_URL")
    # 每次请求独立记录成功提交的任务。
    submissions = []

    # 把提交能力开放给当前主模型。
    @tool
    # 每次调用创建一条新的远程任务。
    async def start_background_task(description: str) -> dict[str, str]:
        """提交一个独立的远端研究任务，立即拿到后台运行标识。"""
        # 连接本次配置的服务端。
        client = get_client(url=url)
        # 为此次委派单独开一段远程会话。
        thread = await client.threads.create()
        # 在这段会话中提交任务，等待的是提交响应。
        run = await client.runs.create(
            thread["thread_id"], graph_id,
            input={"messages": [{"role": "user", "content": description}]},
        )
        # 会话编号用于查历史，运行编号用于查这次执行。
        submission = {"thread_id": thread["thread_id"], "run_id": run["run_id"]}
        # 保存提交证据，方便接口调用者核对。
        submissions.append(submission)
        # 把两个编号交回模型，此时远程任务可能还没完成。
        return submission

    # 让主模型知道如何调用刚定义的提交工具。
    agent = build_learning_agent(
        model=get_deepseek_model(), tools=[start_background_task],
        system_prompt="把研究任务提交给 start_background_task，并汇报提交结果。",
    )
    # 等待主 Agent 给出回复，后台工作可继续执行。
    result = await agent.ainvoke({"messages": [("user", req.query)]})
    # 同时给出文字说明和提交记录，空列表表示没有成功登记的提交。
    return {"reply": result["messages"][-1].text, "submissions": submissions}
