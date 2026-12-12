"""Isolated command execution and deployed asynchronous subagent examples."""

import os
import subprocess

from deepagents import create_deep_agent
from deepagents.backends import LocalShellBackend
from fastapi import APIRouter, HTTPException
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model

router = APIRouter(tags=["DeepAgents 学习 Demo"])
SANDBOX_IMAGE = "postgres:16-alpine"


@tool
def sandbox_execute(command: str) -> str:
    """在无网络、只读、无宿主目录挂载的临时 Docker 容器中执行 shell 命令。"""
    try:
        result = subprocess.run(
            ["docker", "run", "--rm", "--pull=never", "--network=none", "--read-only",
             "--cap-drop=ALL", "--security-opt=no-new-privileges", "--pids-limit=64",
             "--memory=128m", "--cpus=0.5", "--user=65534:65534",
             "--entrypoint=/bin/sh", SANDBOX_IMAGE, "-lc", command],
            capture_output=True, text=True, timeout=20, check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return f"沙箱不可用：{type(exc).__name__}"
    return f"exit_code={result.returncode}\n{(result.stdout + result.stderr)[:4000]}"


class ExecuteRequest(BaseModel):
    command: str = Field(default="printf 'sandbox-ok\\n'", min_length=1, max_length=500)


@router.post("/sandbox/run", summary="Docker 隔离执行工具")
def run_sandbox(req: ExecuteRequest):
    return {"result": sandbox_execute.invoke({"command": req.command})}


@router.post("/local-execute/run", summary="官方后端 execute 路径（宿主机，无沙箱）")
def run_local_execute():
    # LocalShellBackend implements SandboxBackendProtocol.execute, but runs on
    # the host with full host permissions. Never forward user/model commands.
    # The Docker tool above is isolated; this fixed command only teaches the API.
    backend = LocalShellBackend(timeout=5, inherit_env=False)
    result = backend.execute("printf 'local-execute-ok\\n'", timeout=5)
    return {"exit_code": result.exit_code, "output": result.output,
            "warning": "LocalShellBackend 在宿主机执行，没有沙箱隔离"}


class AsyncRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


@router.post("/async-subagent/run", summary="调用已部署的异步子 Agent")
async def run_async_subagent(req: AsyncRequest):
    graph_id = os.getenv("DEEPAGENTS_ASYNC_GRAPH_ID")
    url = os.getenv("DEEPAGENTS_ASYNC_URL")
    if not graph_id or not url:
        raise HTTPException(status_code=503, detail="需配置已部署图的 DEEPAGENTS_ASYNC_GRAPH_ID 和 DEEPAGENTS_ASYNC_URL")
    agent = create_deep_agent(
        model=get_deepseek_model(),
        subagents=[{"name": "background-researcher", "description": "异步执行独立研究任务",
                    "graph_id": graph_id, "url": url}],
        system_prompt="需要独立研究时调用异步子 Agent；说明任务已提交还是已完成。",
    )
    result = await agent.ainvoke({"messages": [{"role": "user", "content": req.query}]})
    return {"reply": str(result["messages"][-1].content)}
