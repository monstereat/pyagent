"""同一个任务可以执行多次。task_id 用来查任务，run_id 用来分辨新旧两次执行。"""

import asyncio
import os
from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from langchain_core.tools import tool
from langgraph_sdk import get_client
from pydantic import BaseModel, Field

from .demo import lookup_architecture

router = APIRouter(prefix="/async-subagent/tasks", tags=["DeepAgents 学习 Demo"])


class Update(BaseModel, extra="forbid", str_strip_whitespace=True):
    description: str = Field(min_length=1, max_length=2000)


class Start(Update):
    description: str = Field(default="planning", min_length=1, max_length=2000)
    mode: Literal["local", "remote"] = "local"
    # 留几秒方便在 Swagger 里点取消。测试时可以设为 0。
    delay_seconds: int = Field(default=5, ge=0, le=60)


# 本地任务和远程任务对外给出一样的编号和状态，只有程序自己需要知道如何停止它们。
@dataclass
class Job:
    request: Start
    task_id: str = field(default_factory=lambda: uuid4().hex)
    thread_id: str = field(default_factory=lambda: uuid4().hex)
    run_id: str = ""
    status: str = "pending"
    result: str | None = None
    worker: asyncio.Task | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    history: list[str] = field(default_factory=list)

    def view(self):
        return {"task_id": self.task_id, "thread_id": self.thread_id, "run_id": self.run_id,
                "mode": self.request.mode, "status": self.status, "result": self.result,
                "instructions": self.history.copy()}


# 只面向单人、单进程学习。服务重启后本地登记表会丢失。
jobs: dict[str, Job] = {}
ACTIVE = {"pending", "running", "queued"}


def remote():
    url = os.getenv("DEEPAGENTS_ASYNC_URL")
    graph_id = os.getenv("DEEPAGENTS_ASYNC_GRAPH_ID")
    if not url or not graph_id:
        raise HTTPException(503, "需配置 DEEPAGENTS_ASYNC_GRAPH_ID 和 DEEPAGENTS_ASYNC_URL")
    return get_client(url=url), graph_id


# 不把远端的请求头、地址和错误正文转给浏览器。
async def _call(request):
    try:
        return await request
    except Exception as exc:
        raise HTTPException(502, "远端请求失败，请核对服务状态和任务编号") from exc


# 本地助手逐条查知识卡。更新后旧任务即使稍晚返回，也不能盖掉新结果。
async def _research(job, run_id):
    try:
        await asyncio.sleep(job.request.delay_seconds)
        notes = [await lookup_architecture.ainvoke({"topic": topic}) for topic in job.history]
        if job.run_id == run_id:
            job.result = "\n".join(notes)
            job.status = "success"
    except Exception:
        if job.run_id == run_id:
            job.status = "error"
            job.result = "知识卡查询失败"


# 同一个 thread 保存前后两次的要求。每次追加要求都创建新的 run。
async def _launch(job, description):
    if job.request.mode == "remote":
        client, graph_id = remote()
        if not job.history:
            job.thread_id = (await _call(client.threads.create()))["thread_id"]
        run = await _call(client.runs.create(
            job.thread_id, graph_id, input={"messages": [{"role": "user", "content": description}]},
            multitask_strategy="interrupt",
        ))
        job.run_id = run["run_id"]
        job.status = "pending"
    else:
        if job.worker and not job.worker.done():
            job.worker.cancel()
        job.run_id = uuid4().hex
        job.status = "running"
        job.worker = asyncio.create_task(_research(job, job.run_id))
    job.history.append(description)
    job.result = None
    return job.view()


# 远端只在查询时刷新。成功后再取最后一条回复，不能把“已提交”当作答案。
async def _refresh(job):
    if job.request.mode == "remote" and job.status in ACTIVE:
        client, _ = remote()
        run = await _call(client.runs.get(job.thread_id, job.run_id))
        if run["status"] == "success":
            thread = await _call(client.threads.get(job.thread_id))
            messages = (thread.get("values") or {}).get("messages") or []
            job.result = messages[-1].get("content") if messages else None
        job.status = run["status"]
    return job.view()


def _find(task_id):
    if task_id not in jobs:
        raise HTTPException(404, "当前进程没有登记这个任务")
    return jobs[task_id]


@router.post("", summary="把工作交出去后，怎样先拿到一个查询编号？")
# 本地用 planning、filesystem、subagents 或 context 查知识卡。远程模式才需要部署服务。
async def start_async_task(req: Start):
    job = Job(req)
    response = await _launch(job, req.description)
    jobs[job.task_id] = job
    return response


@router.get("/{task_id}", summary="后台任务做完了吗？结果在哪里？")
# 用同一个 task_id 再查一次。只有 success 才表示工作已完成。
async def check_async_task(task_id: str):
    job = _find(task_id)
    async with job.lock:
        return await _refresh(job)


@router.get("", summary="怎样一次查看刚才派出去的所有工作？")
# 列表和单条查询走相同的刷新逻辑，避免两个页面给出不同的进度。
async def list_async_tasks():
    return [await check_async_task(key) for key in list(jobs)]


@router.post("/{task_id}/update", summary="忘交代一件事，怎样让助手带上新要求再做一次？")
# 保留原来的任务编号和会话。正在跑的旧版本让位给新版本，已经完成的也可以追问。
async def update_async_task(task_id: str, req: Update):
    job = _find(task_id)
    async with job.lock:
        return await _launch(job, req.description)


@router.post("/{task_id}/cancel", summary="怎样真的停止后台工作，而不只是关掉页面？")
# 先查进度，已经结束的任务不能再取消。执行中的任务交给原来启动它的服务停止。
async def cancel_async_task(task_id: str):
    job = _find(task_id)
    async with job.lock:
        await _refresh(job)
        if job.status not in ACTIVE:
            raise HTTPException(409, "任务已经结束，无法取消")
        if job.request.mode == "remote":
            client, _ = remote()
            await _call(client.runs.cancel(job.thread_id, job.run_id, wait=True))
            return await _refresh(job)
        job.worker.cancel()
        await asyncio.gather(job.worker, return_exceptions=True)
        job.status = "cancelled"
        return job.view()


# 让主模型也能调用同一组操作。它只能管理自己在这次对话中提交的任务。
def management_tools(submissions):
    def owned(task_id):
        if not any(item["task_id"] == task_id for item in submissions):
            raise HTTPException(404, "这次对话没有提交该任务")
        return task_id

    @tool("start_async_task")
    async def start(description: str) -> dict:
        """提交一个远端研究任务，立即拿到 task_id。"""
        result = await start_async_task(Start(mode="remote", description=description))
        submissions.append(result)
        return result

    @tool("check_async_task")
    async def check(task_id: str) -> dict:
        """查询最新进度和结果。"""
        return await check_async_task(owned(task_id))

    @tool("update_async_task")
    async def update(task_id: str, description: str) -> dict:
        """在原会话追加要求并重新执行。"""
        return await update_async_task(owned(task_id), Update(description=description))

    @tool("cancel_async_task")
    async def cancel(task_id: str) -> dict:
        """停止正在执行的任务。"""
        return await cancel_async_task(owned(task_id))

    @tool("list_async_tasks")
    async def listing() -> list:
        """列出本次委派出去的所有任务。"""
        return [await check_async_task(item["task_id"]) for item in submissions]

    return [start, check, update, cancel, listing]
