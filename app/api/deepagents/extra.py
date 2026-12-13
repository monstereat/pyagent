# 比较三种执行位置。容器和本机返回命令结果，远程任务先返回查询编号。
"""Isolated command execution and deployed asynchronous subagent examples."""

# 运行 Docker 客户端或本机固定命令，并收集执行输出。
import subprocess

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


@router.post(
    "/sandbox/run",
    summary="怎样让命令只在临时 Docker 容器里运行？",
    description=(
        "和本机执行对照，弄清命令能访问什么、跑完后还留下什么。\n\n"
        "先准备本地 `postgres:16-alpine` 镜像。看 `result` 里的 `exit_code` 和输出，隔离条件要对照 `docker run` 参数。\n\n"
        "源码入口 `extra.py → sandbox_execute`。"
    ),
)
# 学习怎样把命令放进临时容器，限制它能接触的文件和网络。
# 沿 sandbox_execute 看 Docker 参数。容器不挂载项目目录，关闭网络，运行结束后自动移除。
# 程序只取回退出码和输出。命令运行成功，也不会把容器里的文件自动带回项目。
def run_sandbox(req: ExecuteRequest):
    # 用工具约定的参数名调用，和模型选中它时走同一条路径。
    return {"result": sandbox_execute.invoke({"command": req.command})}


@router.post(
    "/local-execute/run",
    summary="程序直接在你的电脑上运行命令，会发生什么？",
    description=(
        "先看最简单的一次命令执行，再和容器里的执行方式比较。\n\n"
        "看 `exit_code` 是否为 0、`output` 是否有 `local-execute-ok`，再读 `warning` 确认执行位置。\n\n"
        "源码入口 `extra.py → run_local_execute`。"
    ),
)
# 学习怎么判断命令在哪台机器上运行。这里直接使用启动 FastAPI 的那台电脑。
# 程序只执行预先写好的 printf，所以你不用传命令，也不用启动 Docker。
# 对照 sandbox_execute 看 subprocess.run 启动了谁。即使两次输出相同，能访问的文件范围也不同。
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


@router.post(
    "/async-subagent/run",
    summary="任务交给远端后，主 AI 为什么不用等它做完？",
    description=(
        "本地 `task` 要等结论，后台任务可以先拿编号，稍后再查进度。\n\n"
        "看 `submissions` 里的 `thread_id` 和 `run_id`。它们只能证明提交成功，进度用 task_id 在 /async-subagent/tasks/{task_id} 查。这个实验需要已部署的服务。\n\n"
        "源码入口 `background.py → start_async_task`。"
    ),
)
# 学习主任务如何把耗时的工作交出去，自己先返回。
# 本地 task 要等子任务交回结论。下面的 start_async_task 只等远程服务确认收到任务。
# thread_id 用来找远程会话，run_id 用来找这次执行。拿到两个编号时，研究工作可能还没完成。
async def run_async_subagent(req: AsyncRequest):
    # demo 加载沙箱工具时还没定义知识卡，等请求到达再加载后台助手。
    from .background import management_tools, remote

    # 未部署时先返回 503，避免花费模型额度。
    remote()
    submissions = []
    # 给模型五个工具，和 Swagger 的五个任务接口共用执行逻辑。
    agent = build_learning_agent(
        model=get_deepseek_model(), tools=management_tools(submissions),
        system_prompt="用 start_async_task 提交研究任务，汇报编号。只有用户要求时才查询、追加要求或取消。",
    )
    # 等待主 Agent 给出回复，后台工作可继续执行。
    result = await agent.ainvoke({"messages": [("user", req.query)]})
    # 同时给出文字说明和提交记录，空列表表示没有成功登记的提交。
    return {"reply": result["messages"][-1].text, "submissions": submissions}
