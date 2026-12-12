"""Store-backed files and custom state returned by a compiled subagent."""

from functools import lru_cache
from uuid import uuid4

from deepagents import create_deep_agent
from deepagents.backends import StoreBackend
from deepagents.graph import DeepAgentState
from fastapi import APIRouter
from langchain_core.messages import AIMessage
from langgraph.graph import END, START, StateGraph
from langgraph.store.memory import InMemoryStore
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model

router = APIRouter(tags=["DeepAgents 学习 Demo"])
STORE = InMemoryStore()


def _store_backend() -> StoreBackend:
    return StoreBackend(namespace=lambda _runtime: ("deepagents-demo", "shared-files"), store=STORE)


@lru_cache(maxsize=1)
def _store_agent():
    # StoreBackend shares files across thread IDs. A checkpointer instead saves
    # one thread's graph execution state for interruption and resumption.
    return create_deep_agent(
        model=get_deepseek_model(), backend=_store_backend(), store=STORE,
        system_prompt="你是学习助手。用户要求记住内容时写入 /memory/notes.md；需要时读回。",
    )


class StoreRequest(BaseModel):
    query: str = Field(min_length=1, max_length=1000)
    thread_id: str | None = None


@router.post("/store/run", summary="StoreBackend 跨会话文件")
def run_store(req: StoreRequest):
    thread_id = req.thread_id or str(uuid4())
    result = _store_agent().invoke(
        {"messages": [{"role": "user", "content": req.query}]},
        config={"configurable": {"thread_id": thread_id}},
    )
    return {"thread_id": thread_id, "reply": str(result["messages"][-1].content)}


class LearningState(DeepAgentState):
    research_note: str


def _research(state: LearningState) -> dict:
    note = "子 Agent 已完成独立研究，并将结论写回 research_note。"
    return {"messages": [AIMessage(content=note)], "research_note": note}


def build_state_agent():
    child = StateGraph(LearningState)
    child.add_node("research", _research)
    child.add_edge(START, "research")
    child.add_edge("research", END)
    return create_deep_agent(
        model=get_deepseek_model(), state_schema=LearningState,
        subagents=[{
            "name": "state-researcher",
            "description": "研究任务并把结论写入父 Agent 的 research_note 状态字段。",
            "runnable": child.compile(),
        }],
        system_prompt="收到任务后调用 task 委派 state-researcher，然后总结结果。",
    )


@router.post("/state/run", summary="编译子 Agent 回写自定义图状态")
def run_state():
    result = build_state_agent().invoke({"messages": [{"role": "user", "content": "委派研究任务。"}]})
    return {"reply": str(result["messages"][-1].content),
            "research_note": result.get("research_note")}
