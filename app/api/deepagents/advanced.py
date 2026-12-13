# 先看 start 如何暂停，再看 resume 如何用同一线程编号找到上次的操作。
"""Focused DeepAgents examples: skills, memory, approval and persistence."""

# 用本地数据库保存暂停时的对话和待执行操作。
import sqlite3
# 缓存创建好的对象，后续请求可以复用同一个实例。
from functools import lru_cache
# 用路径对象定位本机的项目文件，拼目录时自动处理分隔符。
from pathlib import Path
# 为每次新建的记录分配独立编号，方便后面按编号找回。
from uuid import uuid4

# 用中间件补充背景资料，并在写笔记前等待人工决定。
from langchain.agents.middleware import AgentMiddleware, HumanInTheLoopMiddleware

# 将虚拟路径映射到本地目录，审批前也用同一规则处理路径。
from .backends import FilesystemBackend, normalize_path
# 用本项目的装配函数把模型、工具和中间件组合为可运行的 Agent。
from .harness import build_learning_agent
# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 让模型像填写工具参数一样按指定字段交付答案。
from langchain.agents.structured_output import ToolStrategy
# 用 SQLite 保存每个线程执行到哪一步。
from langgraph.checkpoint.sqlite import SqliteSaver
# 把审批决定送回先前暂停的执行图。
from langgraph.types import Command
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(tags=["DeepAgents 学习 Demo"])
# 从源文件往上找到项目根目录，启动位置变了也能找到数据。
ROOT = Path(__file__).resolve().parents[3]
# 学习技能随源码一起提供，从当前模块旁边读取。
ASSETS = Path(__file__).parent / "assets"
# 把运行产生的数据和教学源码分开。
DATA = ROOT / ".tmp" / "deepagents-demo"
# 虚拟路径 /notes/ 等对应这个目录下的文件。
FILES = DATA / "files"


# 规定模型最后要交付的两部分内容。
class LessonResult(BaseModel):
    # 直接给学习者阅读的结论。
    summary: str = Field(description="给学习者的简明结论")
    # 列出讲过的概念，方便前端单独展示。
    concepts: list[str] = Field(description="实际涉及的核心概念")


# 开始新任务或在原对话里继续提问时使用。
class AdvancedRequest(BaseModel):
    # 避免提交空问题或过长的学习材料。
    query: str = Field(min_length=1, max_length=2000)
    # 留空新建会话，传旧编号就找回之前的进度。
    thread_id: str | None = None


# 恢复时只需要指明哪次暂停以及你的决定。
class ResumeRequest(BaseModel):
    # 必须沿用开始接口返回的编号。
    thread_id: str
    # true 同意执行，false 拒绝这次写入。
    approve: bool


# 准备可重复使用的本地记忆和只读教学资料。
def _backend():
    # 首次运行时连同缺失的上级目录一起创建。
    FILES.mkdir(parents=True, exist_ok=True)
    # 约定每轮都会读取同一份学习偏好。
    memory_file = FILES / "memory" / "AGENTS.md"
    # 为首次保存偏好准备目录。
    memory_file.parent.mkdir(parents=True, exist_ok=True)
    # 只在缺少文件时初始化，避免覆盖之前的偏好。
    if not memory_file.exists():
        # 先写入占位内容，让第一轮也能正常读到记忆。
        memory_file.write_text("# 学习偏好\n暂无持久记忆。\n", encoding="utf-8")
    # 同一套文件工具既能读技能，也能把用户笔记写到数据目录。
    return FilesystemBackend(FILES, ASSETS)


# 在原问题之外补充最新偏好和可选技能。
class LearningContext(AgentMiddleware):
    """每次模型调用加载当前记忆和技能索引。技能正文由 read_file 按需读取。"""

    # 每次请求模型前重新准备背景，以便下一轮读到刚更新的记忆。
    def wrap_model_call(self, request, handler):
        # 确定偏好文件在磁盘上的位置。
        memory = FILES / 'memory' / 'AGENTS.md'
        # 这里先放技能目录，不把所有教程全文发给模型。
        items = []
        # 按固定顺序扫描每个技能文件夹里的说明书。
        for skill in sorted((ASSETS / 'skills').glob('*/SKILL.md')):
            # 只取两条分隔线之间的文件头，正文留到使用时再读。
            header = skill.read_text(encoding='utf-8').split('---', 2)[1]
            # 这里只挑以字段名开头的行，能读到名称和用途，但不会解析 allowed-tools 下缩进的列表。
            metadata = [line for line in header.splitlines() if line.startswith(('name:', 'description:', 'allowed-tools:'))]
            # 附上可供文件工具读取的路径，模型需要时可以再查正文。
            items.append(f"{'/skills/' + skill.relative_to(ASSETS).as_posix()}：{', '.join(metadata)}")
        # 把偏好、技能索引和使用说明合成这轮系统提示。
        prompt = (
            request.system_prompt + '\n技能索引：\n' + '\n'.join(items)
            + '\n以下是共享记忆资料：\n' + memory.read_text(encoding='utf-8')
        )
        # 用补充后的提示继续调用模型，用户原问题保持不变。
        return handler(request.override(system_prompt=prompt))


# 识别这次工具调用是否要写入笔记目录。
def _note_write(request):
    # 先统一路径写法，再判断所在目录。
    try:
        # 只对归一化后落在 /notes/ 下的目标触发这条规则。
        return normalize_path(request.tool_call['args']['file_path']).startswith('/notes/')
    # 缺参数或路径格式有问题时，无法按笔记路径匹配。
    except (KeyError, TypeError, ValueError):
        # 本规则不触发，实际写入仍要通过文件工具自己的检查。
        return False


# 复用同一个保存器，避免每次请求都开新连接。
@lru_cache(maxsize=1)
# 为等待人工决定的任务提供重启后仍能读取的检查点。
def _checkpointer():
    # 数据库文件需要先有父目录。
    DATA.mkdir(parents=True, exist_ok=True)
    # 让请求处理线程可以共用连接，进度保存在本地 SQLite 文件。
    return SqliteSaver(sqlite3.connect(DATA / "learning-checkpoints.sqlite", check_same_thread=False))


# 当前进程只装配一次，多个会话通过各自的 thread_id 区分。
@lru_cache(maxsize=1)
# 将背景资料、审批、结构化答案和持久化接到同一个 Agent。
def _agent():
    # 按工具名和路径决定什么时候暂停，让人先看将要写的内容。
    approval = HumanInTheLoopMiddleware(interrupt_on={
        name: {'allowed_decisions': ['approve', 'reject'], 'when': _note_write}
        for name in ('write_file', 'edit_file')
    })
    # 把文件存储与进度保存分开，笔记存在磁盘，执行位置写进数据库。
    return build_learning_agent(
        model=get_deepseek_model(), backend=_backend(),
        # 先给模型看偏好和技能目录，再让审批规则检查写入请求。
        middleware=[LearningContext(), approval],
        # 回答按 LessonResult 交付，暂停位置交给 SQLite 保存。
        response_format=ToolStrategy(LessonResult), checkpointer=_checkpointer(),
        system_prompt=(
            "你是架构学习导师。需要解释设计时，先读取 explain-design 的技能正文。"
            "只在用户明确要求记住时更新 /memory/AGENTS.md。"
            "写 /notes/ 会触发审批。最后返回结构化结论。"
        ),
    )


# 把执行图的内部返回值整理为前端可识别的两种状态。
def _reply(result: dict, thread_id: str) -> dict:
    # 框架通过这个特殊字段告诉我们是否停在人工确认步骤。
    interrupts = result.get("__interrupt__", ())
    # 有待办操作时还没有最终答案。
    if interrupts:
        # 把原因和原线程编号送给用户，恢复时需要这个编号。
        return {"thread_id": thread_id, "status": "approval_required", "interrupt": str(interrupts[0].value), "output": None}
    # 执行完成后读取按 LessonResult 格式生成的答案。
    structured = result.get("structured_response")
    # 把结构化对象转成接口能直接返回的字段。
    return {"thread_id": thread_id, "status": "completed", "interrupt": None,
            "output": structured.model_dump() if structured else None}


@router.post(
    "/advanced/start",
    summary="AI 写笔记前，程序怎么停下来等你同意？",
    description=(
        "先让 AI 把“等待确认”写进 `/notes/test.md`，观察它在哪里停下。\n\n"
        "看到 `status` 为 `approval_required`，先核对 `interrupt` 里的路径和内容，再记下 `thread_id`。普通问答可能直接完成。\n\n"
        "源码入口 `advanced.py → _note_write`。"
    ),
)
# 学习 AI 怎么记住你的偏好，以及它准备写笔记时，程序怎样留给你一次反悔的机会。
# LearningContext 在提问前加上偏好和技能目录。需要哪份技能说明，模型再用 read_file 读取。
# 写入 /notes/ 前，_note_write 判断这次操作是否需要审批。SQLite 记住待执行的操作，接口先返回 thread_id。
def start(req: AdvancedRequest):
    # 沿用指定线程，否则分配新编号，避免串到其他会话。
    thread_id = req.thread_id or str(uuid4())
    # 把模型或运行环境的错误转换为接口提示。
    try:
        # 以当前问题启动图，用线程编号把进度写到对应检查点。
        result = _agent().invoke(
            {"messages": [{"role": "user", "content": req.query}]},
            config={"configurable": {"thread_id": thread_id}, "recursion_limit": 80},
        )
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    # 判断当前是需要审批，还是已有最终答案。
    return _reply(result, thread_id)


@router.post(
    "/advanced/resume",
    summary="点了同意或拒绝后，AI 怎么接着刚才的任务做？",
    description=(
        "理解为什么第二个请求只传编号和决定，就能接着写上一份笔记。\n\n"
        "核对笔记是否真的写入。任务完成时再看 `output.summary` 和 `output.concepts`。没有待审批操作时返回 409。\n\n"
        "源码入口 `advanced.py → resume`。"
    ),
)
# 学习怎么接着审批前的任务做，避免让 AI 再写一份内容不同的笔记。
# 程序按 thread_id 找回当时准备好的路径和正文。Command 只把你的决定送回暂停处。
# 同意才会执行这批写入。拒绝后模型仍能继续回答，所以还要检查笔记有没有真的写入。
def resume(req: ResumeRequest):
    # 用原编号找到那次暂停，另限制本次允许推进的步数。
    config = {"configurable": {"thread_id": req.thread_id}, "recursion_limit": 80}
    # 先看上次保存的任务，不能对空会话直接发批准命令。
    snapshot = _agent().get_state(config)
    # 没有任务或没有任何中断，说明此时没有操作可以批准。
    if not snapshot.tasks or not any(task.interrupts for task in snapshot.tasks):
        # 返回冲突提示，提醒调用方检查编号或是否重复提交。
        raise HTTPException(status_code=409, detail="该 thread_id 没有待审批操作")
    # 把前端布尔值换成审批中间件识别的决定。
    decision = {"type": "approve" if req.approve else "reject"}
    # 取第一个等待处理的中断，查看它包含哪些操作。
    interrupt = next(item for task in snapshot.tasks for item in task.interrupts)
    # 一个中断可能含多个动作，这个示例对它们统一同意或拒绝。
    decisions = [decision] * len(interrupt.value["action_requests"])
    # 用 resume 交回决定，让框架从暂停点继续执行。
    result = _agent().invoke(Command(resume={"decisions": decisions}), config=config)
    # 沿用原编号返回结果，后面如果再次暂停还可继续审批。
    return _reply(result, req.thread_id)
