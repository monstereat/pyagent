# 演示共享 Store，以及编译子 Agent 将字段回写到父图。
"""Store-backed files and custom state returned by a compiled subagent."""

# 从 `functools` 导入 `lru_cache`。
from functools import lru_cache
# 从 `uuid` 导入 `uuid4`。
from uuid import uuid4

# 从 `deepagents` 导入 `create_deep_agent`。
from deepagents import create_deep_agent
# 从 `deepagents.backends` 导入 `StoreBackend`。
from deepagents.backends import StoreBackend
# 从 `deepagents.graph` 导入 `DeepAgentState`。
from deepagents.graph import DeepAgentState
# 从 `fastapi` 导入 `APIRouter`。
from fastapi import APIRouter
# 从 `langchain_core.messages` 导入 `AIMessage`。
from langchain_core.messages import AIMessage
# 从 `langgraph.graph` 导入 `END`、`START`、`StateGraph`。
from langgraph.graph import END, START, StateGraph
# 从 `langgraph.store.memory` 导入 `InMemoryStore`。
from langgraph.store.memory import InMemoryStore
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(tags=["DeepAgents 学习 Demo"])
# 将调用 `InMemoryStore`保存到 `STORE`。
STORE = InMemoryStore()


# 创建共享虚拟文件后端。固定命名空间使不同 thread_id 访问同一批文件。
def _store_backend() -> StoreBackend:
    # 使用常量命名空间共享虚拟文件，避免把文件绑定到某一个会话线程。
    return StoreBackend(namespace=lambda _runtime: ("deepagents-demo", "shared-files"), store=STORE)


# 缓存装配后的对象，后续请求可以复用此实例。
@lru_cache(maxsize=1)
# 定义函数 `_store_agent`。
def _store_agent():
    # StoreBackend shares files across thread IDs. A checkpointer instead saves
    # one thread's graph execution state for interruption and resumption.
    # 向调用方返回把模型、工具与中间件装配为可执行的图。
    return create_deep_agent(
        # 传入模型：取得项目配置的 DeepSeek 模型对象。
        model=get_deepseek_model(), backend=_store_backend(), store=STORE,
        # 传入系统提示词：本行定义的文本。
        system_prompt="你是学习助手。用户要求记住内容时写入 /memory/notes.md；需要时读回。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 声明 `StoreRequest`，为 FastAPI 校验数据并生成文档结构。
class StoreRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(min_length=1, max_length=1000)
    # 声明会话线程标识的类型，初始值由空值 `None`给出。
    thread_id: str | None = None


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/store/run", summary="StoreBackend 跨会话文件")
# 定义函数 `run_store`。
def run_store(req: StoreRequest):
    # 将`req.thread_id or str(uuid4())`保存到 `thread_id`。
    thread_id = req.thread_id or str(uuid4())
    # 将同步运行已装配的图或工具保存到 `result`。
    result = _store_agent().invoke(
        # 在当前字典中设置消息列表：构造列表。
        {"messages": [{"role": "user", "content": req.query}]},
        # 传入`config`：按下列键值组装字典。
        config={"configurable": {"thread_id": thread_id}},
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 向调用方返回按下列键值组装字典。
    return {"thread_id": thread_id, "reply": str(result["messages"][-1].content)}


# 声明 `LearningState`，扩展父图和子图共用的 Agent 状态字段。
class LearningState(DeepAgentState):
    # 声明研究笔记的类型。
    research_note: str


# 定义函数 `_research`，让子图产出消息和可回写的研究字段。
def _research(state: LearningState) -> dict:
    # 将文本 `子 Agent 已完成独立研究，并将结论写回 research_note。`保存到 `note`。
    note = "子 Agent 已完成独立研究，并将结论写回 research_note。"
    # 向调用方返回按下列键值组装字典。
    return {"messages": [AIMessage(content=note)], "research_note": note}


# 先编译研究子图，再把它装进使用同一套自定义字段的父 Agent。
def build_state_agent():
    # 将调用 `StateGraph`保存到 `child`。
    child = StateGraph(LearningState)
    # 向图中加入执行节点。
    child.add_node("research", _research)
    # 指定图中两个节点之间的执行顺序。
    child.add_edge(START, "research")
    # 指定图中两个节点之间的执行顺序。
    child.add_edge("research", END)
    # 向调用方返回把模型、工具与中间件装配为可执行的图。
    return create_deep_agent(
        # 传入模型：取得项目配置的 DeepSeek 模型对象。
        model=get_deepseek_model(), state_schema=LearningState,
        # 传入子 Agent 配置：构造列表。
        subagents=[{
            # 在当前字典中设置名称：文本 `state-researcher`。
            "name": "state-researcher",
            # 在当前字典中设置供文档或模型阅读的说明：文本 `研究任务并把结论写入父 Agent 的 research_note 状态字段。`。
            "description": "研究任务并把结论写入父 Agent 的 research_note 状态字段。",
            # 在当前字典中设置`runnable`：编译图或预先准备正则表达式。
            "runnable": child.compile(),
        # 结束当前参数列表或数据容器，回到外层表达式。
        }],
        # 传入系统提示词：本行定义的文本。
        system_prompt="收到任务后调用 task 委派 state-researcher，然后总结结果。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/state/run", summary="编译子 Agent 回写自定义图状态")
# 定义函数 `run_state`。
def run_state():
    # 将同步运行已装配的图或工具保存到 `result`。
    result = build_state_agent().invoke({"messages": [{"role": "user", "content": "委派研究任务。"}]})
    # 向调用方返回按下列键值组装字典。
    return {"reply": str(result["messages"][-1].content),
            # 在当前字典中设置研究笔记：从结果读取研究笔记。
            "research_note": result.get("research_note")}
