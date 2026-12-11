"""A ReAct agent assembled from LangGraph nodes and conditional edges."""

from fastapi import APIRouter, HTTPException
from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model
from app.api.langchain.lesson.ReAct.langchain import calculator, current_time


router = APIRouter(prefix="/lesson/react", tags=["LangGraph ReAct"])

TOOLS = [calculator, current_time]
SYSTEM_PROMPT = (
    "你是一个 ReAct 助手。根据问题判断是否调用 calculator 或 current_time 工具，"
    "结合工具结果给出简洁、准确的最终答复。"
)


class ReActRequest(BaseModel):
    """LangGraph ReAct 示例的请求参数。"""

    question: str = Field(min_length=1, max_length=4000, description="需要处理的问题")


class ReActResponse(BaseModel):
    """LangGraph ReAct Agent 的执行结果。"""

    answer: str = Field(description="ReAct Agent 的最终答复")
    tools_used: list[str] = Field(description="本次调用的工具名称")


def call_model(state: MessagesState) -> dict[str, list]:
    model = get_deepseek_model().bind_tools(TOOLS)
    messages = [SystemMessage(content=SYSTEM_PROMPT), *state["messages"]]
    return {"messages": [model.invoke(messages)]}


builder = StateGraph(MessagesState)
builder.add_node("agent", call_model)
builder.add_node("tools", ToolNode(TOOLS))
builder.add_edge(START, "agent")
builder.add_conditional_edges(
    "agent",
    tools_condition,
    {"tools": "tools", END: END},
)
builder.add_edge("tools", "agent")
graph = builder.compile()


@router.post(
    "/run",
    summary="运行 LangGraph ReAct Agent",
    description=(
        "通过 LangGraph 显式编排模型节点与工具节点。DeepSeek 可选择调用 "
        "`calculator` 或 `current_time`，工具执行后会回到模型节点生成最终答复。"
    ),
    response_description="返回最终答复和本次实际调用的工具名称。",
    response_model=ReActResponse,
)
def run_react(req: ReActRequest) -> ReActResponse:
    try:
        result = graph.invoke(
            {"messages": [{"role": "user", "content": req.question}]},
            config={"recursion_limit": 16},
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    messages = result["messages"]
    used_tools = list(dict.fromkeys(
        message.name for message in messages
        if isinstance(message, ToolMessage) and message.name
    ))
    return ReActResponse(answer=str(messages[-1].content), tools_used=used_tools)
