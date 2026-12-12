# 把技能、记忆与文件审批接入图，用 SQLite 恢复中断。
"""Focused DeepAgents examples: skills, memory, approval and persistence."""

# 导入 `sqlite3`，供本模块调用。
import sqlite3
# 从 `functools` 导入 `lru_cache`。
from functools import lru_cache
# 从 `pathlib` 导入 `Path`。
from pathlib import Path
# 从 `uuid` 导入 `uuid4`。
from uuid import uuid4

# 从 `deepagents` 导入 `create_deep_agent`。
from deepagents import create_deep_agent
# 从 `deepagents.backends` 导入 `CompositeBackend`、`FilesystemBackend`。
from deepagents.backends import CompositeBackend, FilesystemBackend
# 从 `deepagents.middleware.filesystem` 导入 `FilesystemPermission`。
from deepagents.middleware.filesystem import FilesystemPermission
# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `langchain.agents.structured_output` 导入 `ToolStrategy`。
from langchain.agents.structured_output import ToolStrategy
# 从 `langgraph.checkpoint.sqlite` 导入 `SqliteSaver`。
from langgraph.checkpoint.sqlite import SqliteSaver
# 从 `langgraph.types` 导入 `Command`。
from langgraph.types import Command
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(tags=["DeepAgents 学习 Demo"])
# 将`Path(__file__).resolve().parents[3]`保存到 `ROOT`。
ROOT = Path(__file__).resolve().parents[3]
# 将`Path(__file__).parent / 'assets'`保存到 `ASSETS`。
ASSETS = Path(__file__).parent / "assets"
# 将`ROOT / '.tmp' / 'deepagents-demo'`保存到 `DATA`。
DATA = ROOT / ".tmp" / "deepagents-demo"
# 将`DATA / 'files'`保存到 `FILES`。
FILES = DATA / "files"


# 声明 `LessonResult`，为 FastAPI 校验数据并生成文档结构。
class LessonResult(BaseModel):
    # 声明摘要的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    summary: str = Field(description="给学习者的简明结论")
    # 声明`concepts`的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    concepts: list[str] = Field(description="实际涉及的核心概念")


# 声明 `AdvancedRequest`，为 FastAPI 校验数据并生成文档结构。
class AdvancedRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(min_length=1, max_length=2000)
    # 声明会话线程标识的类型，初始值由空值 `None`给出。
    thread_id: str | None = None


# 声明 `ResumeRequest`，为 FastAPI 校验数据并生成文档结构。
class ResumeRequest(BaseModel):
    # 声明会话线程标识的类型。
    thread_id: str
    # 声明批准的类型。
    approve: bool


# 组装按路径分流的文件后端：技能从随项目发布的资料目录读取，其余文件放进 Demo 数据目录。
def _backend():
    # 按需创建目录。
    FILES.mkdir(parents=True, exist_ok=True)
    # 将`FILES / 'memory' / 'AGENTS.md'`保存到 `memory_file`。
    memory_file = FILES / "memory" / "AGENTS.md"
    # 按需创建目录。
    memory_file.parent.mkdir(parents=True, exist_ok=True)
    # 只有满足 `not memory_file.exists()` 才进入此分支。
    if not memory_file.exists():
        # 按指定编码写入文本。
        memory_file.write_text("# 学习偏好\n暂无持久记忆。\n", encoding="utf-8")
    # 向调用方返回根据虚拟路径前缀选择文件后端。
    return CompositeBackend(
        # 未命中专用前缀的文件都映射到 Demo 数据目录。
        default=FilesystemBackend(root_dir=FILES, virtual_mode=True),
        # 将 /skills/ 下的虚拟路径交给技能资料所在的目录。
        routes={"/skills/": FilesystemBackend(root_dir=ASSETS, virtual_mode=True)},
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 缓存装配后的对象，后续请求可以复用此实例。
@lru_cache(maxsize=1)
# 定义函数 `_checkpointer`，创建可按 thread_id 保存与恢复的 SQLite 检查点。
def _checkpointer():
    # 按需创建目录。
    DATA.mkdir(parents=True, exist_ok=True)
    # 向调用方返回使用 SQLite 保存和读取图检查点。
    return SqliteSaver(sqlite3.connect(DATA / "checkpoints.sqlite", check_same_thread=False))


# 缓存装配后的对象，后续请求可以复用此实例。
@lru_cache(maxsize=1)
# 构建供启动与审批恢复路由共同使用的进阶 Agent。
def _agent():
    # 向调用方返回把模型、工具与中间件装配为可执行的图。
    return create_deep_agent(
        # 传入模型：取得项目配置的 DeepSeek 模型对象。
        model=get_deepseek_model(),
        # 传入文件后端：调用 `_backend`。
        backend=_backend(),
        # 注册技能目录。外层 /skills/ 用于选后端，内层 skills/ 对应资料子目录。
        skills=["/skills/skills/"],
        # 每轮从这个虚拟路径加载共享记忆文件。
        memory=["/memory/AGENTS.md"],
        # 传入权限规则：构造列表。
        permissions=[
            # 直接拒绝受保护路径的写入。
            FilesystemPermission(operations=["write"], paths=["/protected/**"], mode="deny"),
            # 笔记写入前暂停图，由外部请求提供审批决定。
            FilesystemPermission(operations=["write"], paths=["/notes/**"], mode="interrupt"),
        # 结束当前参数列表或数据容器，回到外层表达式。
        ],
        # 传入结构化输出规则：用工具调用约束模型的结构化输出。
        response_format=ToolStrategy(LessonResult),
        # 传入图状态检查点组件：调用 `_checkpointer`。
        checkpointer=_checkpointer(),
        # 传入系统提示词：本行定义的文本。
        system_prompt=(
            # 本行定义的文本。
            "你是架构学习导师。需要解释设计时，先读取 explain-design 技能。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "持久记忆在 /memory/AGENTS.md；只有用户明确要求记住时才写入。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "写 /notes/ 前必须等待人工批准。最后返回结构化结论。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 定义函数 `_reply`。
def _reply(result: dict, thread_id: str) -> dict:
    # 将从结果读取`__interrupt__`保存到 `interrupts`。
    interrupts = result.get("__interrupt__", ())
    # 只有满足 `interrupts` 才进入此分支。
    if interrupts:
        # 向调用方返回按下列键值组装字典。
        return {"thread_id": thread_id, "status": "approval_required", "interrupt": str(interrupts[0].value), "output": None}
    # 将从结果读取`structured_response`保存到 `structured`。
    structured = result.get("structured_response")
    # 向调用方返回按下列键值组装字典。
    return {"thread_id": thread_id, "status": "completed", "interrupt": None,
            # 在当前字典中设置输出：`structured.model_dump() if structured else None`。
            "output": structured.model_dump() if structured else None}


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/advanced/start", summary="技能、记忆、结构化输出与持久化断点")
# 定义函数 `start`。
def start(req: AdvancedRequest):
    # 将`req.thread_id or str(uuid4())`保存到 `thread_id`。
    thread_id = req.thread_id or str(uuid4())
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 将同步运行已装配的图或工具保存到 `result`。
        result = _agent().invoke(
            # 在当前字典中设置消息列表：构造列表。
            {"messages": [{"role": "user", "content": req.query}]},
            # 传入`config`：按下列键值组装字典。
            config={"configurable": {"thread_id": thread_id}, "recursion_limit": 80},
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # 向调用方返回调用 `_reply`。
    return _reply(result, thread_id)


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/advanced/resume", summary="批准或拒绝文件写入后恢复执行")
# 定义函数 `resume`。
def resume(req: ResumeRequest):
    # 将按下列键值组装字典保存到 `config`。
    config = {"configurable": {"thread_id": req.thread_id}, "recursion_limit": 80}
    # 用同一个 thread_id 读取暂停时保存的图状态。
    snapshot = _agent().get_state(config)
    # 只有满足 `not snapshot.tasks or not any((task.interrupts for task in snapshot.tasks))` 才进入此分支。
    if not snapshot.tasks or not any(task.interrupts for task in snapshot.tasks):
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=409, detail="该 thread_id 没有待审批操作")
    # 将 HTTP 请求中的布尔值转换为中间件识别的审批决定。
    decision = {"type": "approve" if req.approve else "reject"}
    # 向暂停的图提交决定，由 LangGraph 从中断点继续执行。
    result = _agent().invoke(Command(resume={"decisions": [decision]}), config=config)
    # 向调用方返回调用 `_reply`。
    return _reply(result, req.thread_id)
