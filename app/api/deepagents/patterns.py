# Store 让不同对话能读到同一份资料，自定义状态让父任务能拿到子任务的字段。
"""Store-backed files and custom state returned by a compiled subagent."""

# 缓存创建好的对象，后续请求可以复用同一个实例。
from functools import lru_cache
# 为每次新建的记录分配独立编号，方便后面按编号找回。
from uuid import uuid4

# 沿用父任务的基础状态和工具装配逻辑。
from .harness import DeepAgentState, build_learning_agent
# 让多个会话通过相同的存储分区访问文件。
from .backends import StoreBackend
# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter
# 让研究步骤的结论也能作为助手回答被父任务提取。
from langchain_core.messages import AIMessage
# 用起点、研究步骤和终点搭一条最小工作流。
from langgraph.graph import END, START, StateGraph
# 共享资料保存在进程内存中，服务重启会丢失。
from langgraph.store.memory import InMemoryStore
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(tags=["DeepAgents 学习 Demo"])
# 多个请求访问同一个对象，所以换会话还能查到文件。
STORE = InMemoryStore()


# 为演示文件选择公共存放位置。
def _store_backend() -> StoreBackend:
    # 分区名固定，不包含线程编号，两个会话才能读取同一路径。
    return StoreBackend(namespace=("deepagents-demo", "shared-files"))


# 缓存装配好的 Agent，避免每次请求重建。
@lru_cache(maxsize=1)
# 让文件工具能通过运行环境找到上面的共享存储。
def _store_agent():
    # 同时指定保存规则和实际存储对象。检查点记执行进度，这里只共享文件。
    return build_learning_agent(
        # backend 负责把文件名换成存储键，store 才是真正保管内容的对象。
        model=get_deepseek_model(), backend=_store_backend(), store=STORE,
        system_prompt="你是学习助手。用户要求记住内容时写入 /memory/notes.md；需要时读回。",
    )


# 允许用不同会话测试读写同一份资料。
class StoreRequest(BaseModel):
    # 可先要求写文件，再换一个会话要求读回。
    query: str = Field(min_length=1, max_length=1000)
    # 用来区分两次提问，不参与共享文件的地址计算。
    thread_id: str | None = None


@router.post(
    "/store/run",
    summary="换一段新对话，AI 怎么读到之前的笔记？",
    description=(
        "用会话 A 保存一个暗号，再让会话 B 只凭文件名找回它。\n\n"
        "两次请求用不同的 `thread_id`。第二次别把暗号写进问题，看 `reply` 能否准确说出它。\n\n"
        "源码入口 `backends.py → StoreBackend`。"
    ),
)
# 学习怎样让两个互不相干的会话共用一份笔记。
# 比如 A 写下暗号，B 只知道文件名。StoreBackend 用共享分区和路径找文件，查找时不用 A 的编号。
# 对照 _store_backend 和 STORE。这里共用的是进程内存，重启服务后笔记就没了。
def run_store(req: StoreRequest):
    # 没传编号时创建新的，方便验证跨会话读取。
    thread_id = req.thread_id or str(uuid4())
    # 将线程号作为运行配置，文件工具仍按共享分区查找。
    result = _store_agent().invoke(
        {"messages": [{"role": "user", "content": req.query}]},
        config={"configurable": {"thread_id": thread_id}},
    )
    # 保留线程号供两次调用对照。
    return {"thread_id": thread_id, "reply": str(result["messages"][-1].content)}


# 在已有消息和文件之外增加一个专门存放研究结论的字段。
class LearningState(DeepAgentState):
    # 父任务可直接取这个字段，无需从回复文字里猜结论。
    research_note: str


# 用固定结果演示回写路径，便于排除模型回答的随机性。
def _research(state: LearningState) -> dict:
    # 这段示例结论由本地代码生成。
    note = "子 Agent 已完成独立研究，并将结论写回 research_note。"
    # 一份给模型阅读，一份供父任务按字段名读取。
    return {"messages": [AIMessage(content=note)], "research_note": note}


# 搭一个能把任务交给研究步骤的主 Agent。
def build_state_agent():
    # 父子双方都认识 research_note，回写时才能保留它。
    child = StateGraph(LearningState)
    # 为研究函数起一个图内使用的步骤名。
    child.add_node("research", _research)
    # 子任务启动后先去做研究。
    child.add_edge(START, "research")
    # 研究一次就结束，把结果交还调用者。
    child.add_edge("research", END)
    # 把编译好的工作流注册成主模型可以委派的对象。
    return build_learning_agent(
        model=get_deepseek_model(), state_schema=LearningState,
        subagents=[{
            "name": "state-researcher",
            "description": "研究任务并把结论写入父 Agent 的 research_note 状态字段。",
            # 把步骤和连线编译为主任务可以直接运行的子图，研究步骤本身无需另问模型。
            "runnable": child.compile(),
        }],
        system_prompt="收到任务后调用 task 委派 state-researcher，然后总结结果。",
    )


@router.post(
    "/state/run",
    summary="子任务做完后，主程序怎么直接拿到研究结果？",
    description=(
        "假设页面要单独展示研究结论，怎样才能不用从 AI 的回答里截取文字？\n\n"
        "对照 `reply` 和 `research_note`。后者是子任务写的固定示例，没调用第二个模型。若为 `null`，就没有拿到这个字段。\n\n"
        "源码入口 `patterns.py → _research`。"
    ),
)
# 学习怎样让子任务把结果直接交给程序。比如页面想单独显示研究结论，就不用从 AI 的回答里截取。
# 主模型选中研究助手后，_research 会交出两份内容。messages 给主模型读，research_note 给程序取。
# 看 harness.py 的 project 如何把新字段带回来。研究结论在示例中写好了，子任务不会再调一次模型。
def run_state():
    # 这条用户消息只是提出要求。主模型要调用 task 并选中 state-researcher，研究函数才会运行。
    result = build_state_agent().invoke({"messages": [{"role": "user", "content": "委派研究任务。"}]})
    # reply 是主模型的总结。页面想单独展示研究结论时，直接读取 research_note。
    return {"reply": str(result["messages"][-1].content),
            "research_note": result.get("research_note")}
