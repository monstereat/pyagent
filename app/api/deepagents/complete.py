"""把分工、汇总、检查、人工确认和跨会话记忆串成一份销售周报。"""

import json
from functools import lru_cache
from typing import Literal
from uuid import uuid4

from fastapi import APIRouter
from langchain.agents import create_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.types import interrupt
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model
from .advanced import ASSETS, DATA
from .backends import FilesystemBackend, StateBackend
from .compaction import HistoryCompaction
from .harness import DeepAgentState, _task_tool
from .permissions import Decision, decide, invoke_lesson, saver
from .quality import RubricReview

router = APIRouter(tags=["DeepAgents 学习 Demo"])
MEMORY = "/memory/last-report.md"


# 把销售数字改掉再跑一次，就能看出报告是不是用了本次数据。
class SalesRequest(BaseModel, extra="forbid"):
    previous: int = Field(default=100000, gt=0, le=10**9)
    current: int = Field(default=82000, ge=0, le=10**9)
    out_of_stock: int = Field(default=2, ge=0, le=10000)
    destination: Literal["reports", "reports/private"] = "reports"
    mode: Literal["local", "deepseek"] = "local"


# 图暂停时，这些字段连同对话和虚拟文件一起保存。恢复时不用再研究一遍。
class ReportState(DeepAgentState, total=False):
    order: dict
    path: str
    memory_used: str
    todos: list[str]
    drafts: list[str]
    evaluations: list[dict]
    archive: str | None
    summary: str | None
    status: str
    actions: list[dict]


# 只有最终交付使用磁盘。临时分析仍留在各自任务的 files 里。
def _disk():
    return FilesystemBackend(DATA / "complete", ASSETS)


# 用三个小程序充当领域助手。它们共用同一份订单，但各自只交回一条结论。
def _analyst(role):
    def analyze(state):
        order = state["order"]
        if role == "sales":
            change = (order["current"] - order["previous"]) / order["previous"]
            note = f"销售额 {order['current']} 元，环比 {change:+.1%}。"
        elif role == "inventory":
            note = f"缺货商品 {order['out_of_stock']} 款。"
        elif order["out_of_stock"]:
            note = "风险：缺货可能影响成交。建议核对缺货时段和订单，优先补货。"
        else:
            note = "风险：只看销售额容易误判原因。建议对比客流量和转化率。"
        # 和主任务共用权限表。每个助手只写自己的文件，合并时互不覆盖。
        path = f"/work/{role}.md"
        if decide("researcher", "write", path)["mode"] != "allow":
            raise PermissionError(path)
        return {"messages": [AIMessage(content=note)], "files": {path: note}}
    return RunnableLambda(analyze)


# 本地模式下，模型的回答由代码生成，方便每次都观察到“漏写风险 → 收到反馈 → 补写”。
# LangChain 仍会真正调用摘要、评分工具和重试逻辑。这里没有请求外部服务。
class PracticeWriter(BaseChatModel):
    # 评分时拿原始资料当对照表。写作时则从作者实际收到的消息里取资料。
    notes: list[str]

    @property
    def _llm_type(self):
        return "sales-practice"

    def bind_tools(self, tools, **kwargs):
        # 评分器只要求返回 Verdict，下面直接按该工具的参数格式回答。
        return self

    def _generate(self, messages, **kwargs):
        instruction = messages[0].text
        if instruction.startswith("按给出的验收标准"):
            # 只查最新一稿，不能把输入资料里的“风险”当成作者已经写过。
            draft = messages[-1].text.rsplit("ai: ", 1)[-1]
            missing = [note for note in self.notes if note not in draft]
            grade = {"result": "needs_revision" if missing else "satisfied",
                     "criteria": missing or ["三份结论齐全"],
                     "explanation": "请补上遗漏的结论" if missing else "可以交给人确认"}
            message = AIMessage(content="", tool_calls=[{"name": "Verdict", "id": uuid4().hex, "args": grade}])
        elif instruction.startswith("概括旧对话"):
            # 只保留旧资料里的上次记录，本次数字始终放在最新一条消息中。
            history = messages[1].text.split("新历史：\n", 1)[1]
            first = json.loads(history.splitlines()[0])["content"]
            message = AIMessage(content=first if first.startswith("上次记录：") else "三位助手已完成分析。")
        else:
            revised = messages[-1].text.startswith("请按验收反馈")
            # 第一稿只摘前两句。修订时把收到的完整资料写进去。
            facts = next(msg.text for msg in messages if msg.text.startswith("请根据以下三条结论"))
            lines = facts.splitlines()[1:]
            message = AIMessage(content="销售周报\n" + "\n".join(lines if revised else lines[:2]))
        return ChatResult(generations=[ChatGeneration(message=message)])


# 要做哪几件事由程序预先排好，避免模型偶尔没选某个助手，让实验无法复现。
JOBS = {"sales": "算销售变化", "inventory": "查缺货数量", "risk": "给出风险和建议"}


def _plan(state):
    calls = [{"name": "task", "id": uuid4().hex, "args": {"subagent_type": role, "description": job}}
             for role, job in JOBS.items()]
    return {"memory_used": _disk().read(MEMORY, None) or "暂无已批准周报",
            "todos": [*JOBS.values(), "写周报并检查", "确认后保存"],
            "messages": [HumanMessage(content="根据本周数据写销售周报"), AIMessage(content="", tool_calls=calls)]}


# task 把每个助手的最后一句话变成 ToolMessage。作者只看这三句，不看助手的推理过程。
def _write(state):
    notes = [msg.text for msg in state["messages"] if isinstance(msg, ToolMessage)]
    if len(notes) != len(JOBS) or len(state["files"]) != len(JOBS):
        return {"status": "research_failed"}
    model = PracticeWriter(notes=notes) if state["order"]["mode"] == "local" else get_deepseek_model()
    skill = (ASSETS / "sales/SKILL.md").read_text(encoding="utf-8")
    review = RubricReview(model, "只检查最后一版周报是否覆盖三条结论，数字要准确，不能猜测因果。")
    # 降低阈值演示摘要。最新一条包含完整事实，压缩旧记录也不会丢掉本周数字。
    compact = HistoryCompaction(model, threshold=100, keep=("messages", 3))
    writer = create_agent(model, system_prompt=skill, middleware=[compact, review])
    result = writer.invoke({"messages": [
        HumanMessage(content="上次记录：" + state["memory_used"]),
        *state["messages"],
        HumanMessage(content="请根据以下三条结论写周报：\n" + "\n".join(notes)),
    ]})
    # 保留每一稿，方便对照到底改了哪一句。
    drafts = [msg.text for msg in result["messages"] if isinstance(msg, AIMessage) and msg.text]
    return {"drafts": drafts, "evaluations": review.evaluations, "files": result.get("files", {}),
            "archive": result.get("compact_history_path"), "summary": result.get("compact_summary"),
            "status": review.evaluations[-1]["result"]}


# 两次写入一起给人看。有一处禁止，就连另一处也不写。
def _publish(state):
    contents = {state["path"]: state["drafts"][-1],
                MEMORY: f"上次已批准 {state['path']}，销售额 {state['order']['current']} 元。"}
    actions = [{"path": path, "content": text, "match": decide("main", "write", path)}
               for path, text in contents.items()]
    if any(item["match"]["mode"] == "deny" for item in actions):
        return {"actions": actions, "status": "denied"}
    if any(item["match"]["mode"] == "interrupt" for item in actions):
        if not interrupt({"actions": actions}):
            return {"actions": actions, "status": "rejected"}
    # interrupt 恢复时从本函数开头重跑，所以所有磁盘写入都放在它后面。
    for item in actions:
        _disk().write(item["path"], item["content"], None)
    return {"actions": actions, "status": "published"}


@lru_cache(maxsize=1)
def _graph():
    specs = [{"name": role, "description": job, "runnable": _analyst(role)} for role, job in JOBS.items()]
    # 复用原有 task 的分发和结果回写。通用助手不参与这份固定计划。
    task = _task_tool(PracticeWriter(notes=[]), specs, ReportState, StateBackend(), None, [])
    graph = StateGraph(ReportState)
    graph.add_sequence([("plan", _plan), ("research", ToolNode([task])), ("write", _write)])
    graph.add_edge(START, "plan")
    graph.add_node("publish", _publish)
    graph.add_conditional_edges("write", lambda s: "publish" if s["status"] == "satisfied" else END)
    graph.add_edge("publish", END)
    return graph.compile(checkpointer=saver("complete"))


# 只返回学习时需要观察的字段，避免把压缩前的大段对话一并发回来。
def _report(thread_id, state):
    response = {key: state.get(key) for key in
                ("todos", "memory_used", "drafts", "evaluations", "archive", "summary", "status", "actions")}
    response["thread_id"] = thread_id
    response["findings"] = {p: text for p, text in state["files"].items() if p.startswith("/work/")}
    if state.get("__interrupt__"):
        response.update(status="approval_required", **state["__interrupt__"][0].value)
    return response


@router.post("/complete/run", summary="三个助手怎样把销售数据写成一份等你确认的周报？",
             description="传 {} 看两稿的差别，再到 /complete/resume 确认。mode 选 deepseek 会调用真实模型，可能产生费用。")
# 先看 findings 的三份资料，再比较 drafts 的两稿。检查通过后仍要等人决定能不能写入。
# 默认完全离线。只有主动选择 deepseek 才会请求模型写作和检查。
def run_complete(req: SalesRequest):
    path = f"/{req.destination}/{uuid4().hex}.md"
    return _report(*invoke_lesson(_graph(), {"order": req.model_dump(), "path": path}))


@router.post("/complete/resume", summary="同意保存周报后，下一次写作能记住什么？")
# 用上一步的 thread_id 找回原稿。同意后再开新任务看 memory_used，拒绝则保留上次记录。
def resume_complete(req: Decision):
    return _report(*invoke_lesson(_graph(), decision=req))
