"""先判断能不能做，再执行工具。实验只操作每次请求独有的虚拟文件。"""

# SQLite 在两次 HTTP 请求之间替我们保管待审批的原始参数。
import sqlite3
from functools import lru_cache
from threading import Lock
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from langchain_core.messages import AIMessage
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import Command, interrupt
from pydantic import BaseModel, Field, field_validator

from .advanced import DATA
from .backends import StateBackend, file_tools, normalize_path
from .harness import DeepAgentState

router = APIRouter(tags=["DeepAgents 学习 Demo"])

# 这是用来对比权限的三个示例身份。实际系统应由服务端确认身份。
Role = Literal["main", "researcher", "reviewer"]


# 同一条规则可以限制读、写或两者。这里支持精确路径和以 /** 结尾的整棵目录。
class Rule(BaseModel):
    operations: list[Literal["read", "write"]]
    paths: list[str] 
    mode: Literal["allow", "deny", "interrupt"]
    reason: str


# 先列小范围的例外，再列大范围的通则。调换顺序会改变结果。
MAIN = [
    Rule(operations=["read", "write"], paths=["/private/**", "/reports/private/**"],
         mode="deny", reason="私人资料不能查看，也不能修改"),
    Rule(operations=["write"], paths=["/reports/drafts/**"],
         mode="allow", reason="草稿可以随时改"),
    Rule(operations=["write"], paths=["/reports/**", "/memory/**"],
         mode="interrupt", reason="正式报告和长期记忆会影响以后，先给人看"),
    Rule(operations=["write"], paths=["/work/**"],
         mode="allow", reason="工作区可以保存中间结果"),
    Rule(operations=["write"], paths=["/**"],
         mode="deny", reason="其他位置只读"),
]
# 研究助手没配自己的规则，所以沿用 MAIN。审查员则换用下面这一整套规则。
REVIEWER = [
    MAIN[0],
    Rule(operations=["write"], paths=["/**"], mode="deny", reason="审查员只能看，不能改"),
    Rule(operations=["read"], paths=["/memory/**"], mode="deny", reason="审查不需要用户记忆"),
]


# 判断单个文件。先统一斜杠，避免同一个文件换个写法就走了不同的规则。
def decide(role: Role, operation: str, path: str) -> dict:
    path = normalize_path(path, directory=True)
    rules = REVIEWER if role == "reviewer" else MAIN
    # 一旦遇到匹配项就返回，后面的宽泛规则不会覆盖前面的特例。
    for number, rule in enumerate(rules, 1):
        if operation not in rule.operations:
            continue
        for pattern in rule.paths:
            # /reports/** 可以匹配 /reports/a，不能匹配 /reports-other/a。
            if path == pattern or (pattern.endswith("/**") and
                                   (path == pattern[:-3] or path.startswith(pattern[:-2]))):
                return {"mode": rule.mode, "rule": number, "pattern": pattern, "reason": rule.reason}
    # 和参考实现一样，未匹配时放行。MAIN 最后一条已经兜住所有其他写入。
    return {"mode": "allow", "rule": None, "reason": "没有匹配的限制"}


# 主实验和权限实验各用自己的数据库，不能拿一个实验的编号去批准另一个。
@lru_cache(maxsize=2)
def saver(lesson: str):
    DATA.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(DATA / f"{lesson}.sqlite", check_same_thread=False))


# 恢复时只能回答同意或拒绝，不接收新路径、新正文或新身份。
class Decision(BaseModel, extra="forbid"):
    thread_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    approve: bool = Field(strict=True)


# 同一进程内两次点击“同意”只处理一次。第二次进来时原任务已经没有待办了。
_resume_lock = Lock()


def invoke_lesson(graph, initial=None, decision: Decision | None = None):
    thread_id = decision.thread_id if decision else uuid4().hex
    config = {"configurable": {"thread_id": thread_id}}
    if decision is None:
        return thread_id, graph.invoke(initial, config)
    with _resume_lock:
        # 先检查当前任务有没有停在 interrupt，不能靠提交 true 凭空创建审批。
        if not graph.get_state(config).interrupts:
            raise HTTPException(409, "这个编号没有待审批的操作，请检查是否已经处理过")
        return thread_id, graph.invoke(Command(resume=decision.approve), config)


# 让 Swagger 直接选工具，方便重复验证同一条规则，不用猜模型会选什么。
class FileRequest(BaseModel, extra="forbid"):
    # 在 Swagger 里试这些请求，每次只换一项参数，就能看到决定为什么变了。
    model_config = {"json_schema_extra": {"examples": [
        {"path": "/reports/week.md"},
        {"path": "/reports/drafts/week.md"},
        {"path": "/reports/private/week.md"},
        {"role": "reviewer", "path": "/reports/drafts/week.md"},
        {"role": "reviewer", "tool": "grep", "path": "/", "pattern": "销售"},
        {"tool": "edit_file", "path": "/reports/week.md", "old_string": "初稿", "content": "终稿"},
    ]}}
    role: Role = "main"
    tool: Literal["read_file", "write_file", "edit_file", "ls", "glob", "grep"] = "write_file"
    path: str = Field(default="/reports/week.md", min_length=1, max_length=240)
    content: str = Field(default="本周销售额 82000 元", max_length=3000)
    old_string: str = Field(default="初稿", min_length=1, max_length=500)
    pattern: str | None = Field(default=None, min_length=1, max_length=100)

    @field_validator("path")
    @classmethod
    def checked_path(cls, path, info):
        # 列目录可以从根目录开始，读写某个文件必须有具体文件名。
        return normalize_path(path, directory=info.data.get("tool") in {"ls", "glob", "grep"})


class FileState(DeepAgentState, total=False):
    request: dict
    match: dict
    status: str


# 路径和读写类型来自实际调用。尤其是 edit_file，不能因它先读文件就只查读权限。
def _authorize(state: FileState):
    req = FileRequest(**state["request"])
    operation = "write" if req.tool in {"write_file", "edit_file"} else "read"
    match = decide(req.role, operation, req.path)
    if match["mode"] == "deny":
        return {"match": match, "status": "denied"}
    if match["mode"] == "interrupt":
        # 重新进入本节点时，interrupt 会交回人的选择。之前没有写过任何东西。
        accepted = interrupt({"request": state["request"], "match": match})
        if not accepted:
            return {"match": match, "status": "rejected"}

    args = {"file_path": req.path}
    if req.tool == "write_file":
        args["content"] = req.content
    elif req.tool == "edit_file":
        args.update(old_string=req.old_string, new_string=req.content)
    elif req.tool in {"ls", "glob", "grep"}:
        args = {"path": req.path}
        if req.tool != "ls":
            args["pattern"] = req.pattern or ("**" if req.tool == "glob" else "销售")

    # 模拟模型提出这一条工具请求。执行和错误处理仍走 /run 的六个真实文件工具。
    call = {"name": req.tool, "args": args, "id": uuid4().hex}
    return {"match": match, "status": "allowed",
            "messages": [AIMessage(content="", tool_calls=[call])]}


# 只把允许查看的文件交给搜索工具，避免返回后再打码漏掉文件名或命中数。
class VisibleFiles(StateBackend):
    def paths(self, runtime):
        role = runtime.state["request"]["role"]
        return [p for p in super().paths(runtime) if decide(role, "read", p)["mode"] == "allow"]


@lru_cache(maxsize=1)
def _file_graph():
    graph = StateGraph(FileState)
    graph.add_node("authorize", _authorize)
    graph.add_node("tools", ToolNode(file_tools(VisibleFiles())))
    graph.add_edge(START, "authorize")
    # 拒绝时根本不会走到执行工具的节点。
    graph.add_conditional_edges("authorize", lambda s: "tools" if s["status"] == "allowed" else END)
    graph.add_edge("tools", END)
    return graph.compile(checkpointer=saver("permissions"))


def _answer(thread_id, state):
    # 不把整个文件表返回给浏览器，避免绕过权限检查看到其他文件。
    req = state["request"]
    reply = {"thread_id": thread_id, "role": req["role"], "tool": req["tool"], "path": req["path"]}
    if state.get("__interrupt__"):
        return {**reply, "status": "approval_required", **state["__interrupt__"][0].value}
    reply.update(match=state["match"], status=state["status"])
    if state["status"] == "allowed":
        msg = state["messages"][-1]
        reply.update(status="failed" if msg.status == "error" else "completed", result=msg.content)
        if req["tool"] in {"edit_file", "write_file"} and msg.status != "error":
            reply["saved"] = state["files"][req["path"]]
    return reply


@router.get("/permissions/rules", summary="研究助手和审查员为什么不能做同样的事？")
# 先看主任务的权限表，再比较两个助手。一个继承，另一个使用自己的整套规则。
def permission_rules():
    return {"main": MAIN, "researcher": "inherit main", "reviewer": REVIEWER,
            "priority": "从上往下取第一条匹配项，未命中则允许"}


@router.post("/permissions/run", summary="同样是写文件，为什么草稿直写、正式稿等审批、私密资料禁止？",
             description="先传 {}，再把 path 换成 /reports/drafts/week.md 或 /reports/private/week.md。"
                         "对比 match.rule，只有 approval_required 能用 thread_id 继续审批。")
# 用同一份模拟文件分别测试直读、搜索、写入和编辑，观察命中哪条规则。
# 每次重新开始，方便换一个角色试同一操作，不会读取项目里的真实文件。
def run_permission(req: FileRequest):
    files = {"/reports/drafts/week.md": "销售初稿", "/reports/week.md": "销售初稿",
             "/private/raw.md": "销售隐私", "/reports/private/raw.md": "销售明细",
             "/memory/style.md": "销售报告偏好"}
    return _answer(*invoke_lesson(_file_graph(), {"request": req.model_dump(), "files": files}))


@router.post("/permissions/resume", summary="批准一次具体操作后，程序怎样继续执行原来的工具？")
# 只有先前被暂停的请求才能继续。被直接拒绝的操作即使传 true 也不能放行。
def resume_permission(req: Decision):
    return _answer(*invoke_lesson(_file_graph(), decision=req))
