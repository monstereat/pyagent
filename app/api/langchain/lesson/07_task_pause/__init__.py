"""A local, resumable task that pauses cooperatively at step boundaries."""

import json
import re
import time
from pathlib import Path
from threading import RLock, Thread
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel, ConfigDict, Field


router = APIRouter(prefix="/lesson/task-pause", tags=["07-用户主动暂停任务"])
DATA = Path(__file__).resolve().parents[5] / ".tmp" / "task-pause-demo"
PAGE = Path(__file__).with_name("index.html")
STYLE = Path(__file__).with_name("style.css")
SCRIPT = Path(__file__).with_name("app.js")
STEP_SECONDS = 1.4
EXAMPLE_THREAD_ID = "0123456789abcdef0123456789abcdef"
EXAMPLE_TASK = "整理本周的技术调研记录"
_lock = RLock()
_jobs: dict[str, dict] = {}


class StartTaskRequest(BaseModel):
    task: str = Field(default=EXAMPLE_TASK, min_length=1, max_length=200)
    total_steps: int = Field(default=8, ge=3, le=12)
    model_config = ConfigDict(json_schema_extra={"example": {
        "task": EXAMPLE_TASK,
        "total_steps": 8,
    }})


class TaskSnapshot(BaseModel):
    thread_id: str
    task: str
    status: Literal["running", "pause_requested", "paused", "completed"]
    completed_steps: int
    total_steps: int
    events: list[str]
    model_config = ConfigDict(json_schema_extra={"example": {
        "thread_id": EXAMPLE_THREAD_ID,
        "task": EXAMPLE_TASK,
        "status": "running",
        "completed_steps": 0,
        "total_steps": 8,
        "events": ["任务已启动"],
    }})


def _path(thread_id: str) -> Path:
    if not re.fullmatch(r"[0-9a-f]{32}", thread_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    return DATA / f"{thread_id}.json"


def _save(job: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    target = _path(job["thread_id"])
    temporary = target.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    temporary.replace(target)


def _load(thread_id: str) -> dict:
    if thread_id in _jobs:
        return _jobs[thread_id]
    target = _path(thread_id)
    if not target.exists():
        raise HTTPException(status_code=404, detail="任务不存在")
    job = json.loads(target.read_text(encoding="utf-8"))
    if job["status"] in ("running", "pause_requested"):
        job["status"] = "paused"
        job["events"].append("服务重启后任务已暂停，可继续执行")
        _save(job)
    _jobs[thread_id] = job
    return job


def _snapshot(job: dict) -> TaskSnapshot:
    return TaskSnapshot.model_validate(job)


def _worker(thread_id: str) -> None:
    while True:
        with _lock:
            job = _jobs[thread_id]
            if job["status"] == "pause_requested":
                job["status"] = "paused"
                job["events"].append("任务已在步骤边界暂停")
                _save(job)
                return
            if job["status"] != "running":
                return
            step = job["completed_steps"] + 1

        time.sleep(STEP_SECONDS)

        with _lock:
            job = _jobs[thread_id]
            if job["status"] not in ("running", "pause_requested"):
                return
            job["completed_steps"] = step
            job["events"].append(f"模拟执行第 {step} 步")
            if step >= job["total_steps"]:
                job["status"] = "completed"
                job["events"].append("模拟任务已完成")
            elif job["status"] == "pause_requested":
                job["status"] = "paused"
                job["events"].append("任务已在步骤边界暂停")
            _save(job)
            if job["status"] != "running":
                return


def _launch(thread_id: str) -> None:
    Thread(target=_worker, args=(thread_id,), daemon=True).start()


@router.get("/demo", response_class=HTMLResponse, summary="打开可点击的暂停任务演示页")
def demo_page() -> str:
    return PAGE.read_text(encoding="utf-8")


@router.get("/style.css", include_in_schema=False)
def demo_style() -> FileResponse:
    return FileResponse(STYLE, media_type="text/css")


@router.get("/app.js", include_in_schema=False)
def demo_script() -> FileResponse:
    return FileResponse(SCRIPT, media_type="application/javascript")


@router.post("/start", response_model=TaskSnapshot, summary="启动模拟长任务")
def start_task(req: StartTaskRequest) -> TaskSnapshot:
    with _lock:
        thread_id = uuid4().hex
        job = {
            "thread_id": thread_id,
            "task": req.task,
            "status": "running",
            "completed_steps": 0,
            "total_steps": req.total_steps,
            "events": ["任务已启动"],
        }
        _jobs[thread_id] = job
        _save(job)
        result = _snapshot(job)
    _launch(thread_id)
    return result


@router.get(
    "/status/{thread_id}", response_model=TaskSnapshot, summary="读取任务进度",
    responses={200: {"content": {"application/json": {"example": {
        "thread_id": EXAMPLE_THREAD_ID, "task": EXAMPLE_TASK,
        "status": "paused", "completed_steps": 1, "total_steps": 8,
        "events": ["任务已启动", "模拟执行第 1 步", "任务已在步骤边界暂停"],
    }}}}},
)
def get_task(thread_id: str) -> TaskSnapshot:
    with _lock:
        return _snapshot(_load(thread_id))


@router.post(
    "/pause/{thread_id}", response_model=TaskSnapshot, summary="请求在下个步骤边界暂停",
    responses={200: {"content": {"application/json": {"example": {
        "thread_id": EXAMPLE_THREAD_ID, "task": EXAMPLE_TASK,
        "status": "pause_requested", "completed_steps": 0, "total_steps": 8,
        "events": ["任务已启动", "用户请求暂停，等待当前步骤结束"],
    }}}}},
)
def pause_task(thread_id: str) -> TaskSnapshot:
    with _lock:
        job = _load(thread_id)
        if job["status"] == "completed":
            raise HTTPException(status_code=409, detail="任务已完成，无法暂停")
        if job["status"] == "running":
            job["status"] = "pause_requested"
            job["events"].append("用户请求暂停，等待当前步骤结束")
            _save(job)
        return _snapshot(job)


@router.post(
    "/resume/{thread_id}", response_model=TaskSnapshot, summary="继续已暂停的任务",
    responses={200: {"content": {"application/json": {"example": {
        "thread_id": EXAMPLE_THREAD_ID, "task": EXAMPLE_TASK,
        "status": "running", "completed_steps": 1, "total_steps": 8,
        "events": ["任务已启动", "模拟执行第 1 步", "任务已在步骤边界暂停", "用户继续任务"],
    }}}}},
)
def resume_task(thread_id: str) -> TaskSnapshot:
    launch = False
    with _lock:
        job = _load(thread_id)
        if job["status"] == "pause_requested":
            job["status"] = "running"
            job["events"].append("撤销暂停请求，任务继续运行")
        elif job["status"] == "paused":
            job["status"] = "running"
            job["events"].append("用户继续任务")
            launch = True
        else:
            raise HTTPException(status_code=409, detail="只有已暂停的任务可以继续")
        _save(job)
        result = _snapshot(job)
    if launch:
        _launch(thread_id)
    return result
