"""Comparison of common routing patterns for the routing lesson."""

from typing import Literal, TypedDict

from fastapi import APIRouter, HTTPException
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model
from app.debug import log


router = APIRouter(
    prefix="/lesson/routing-methods",
    tags=["02-常见路由方式"],
)

Intent = Literal["code", "chat", "general"]


class RouteDecision(BaseModel):
    intent: Intent = Field(
        description="代码问题选 code，日常闲聊选 chat，其他问题选 general",
    )


class RoutingRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000, description="需要分发的问题")


class RoutingResponse(BaseModel):
    intent: Intent = Field(description="识别出的意图分类")
    answer: str = Field(description="对应处理分支生成的回答")


class RoutingState(TypedDict):
    query: str
    intent: Intent
    answer: str


CODE_KEYWORDS = (
    "python", "javascript", "typescript", "java", "golang", "sql", "api",
    "代码", "编程", "报错", "bug", "函数", "算法", "程序", "脚本",
)
CHAT_KEYWORDS = (
    "你好", "您好", "嗨", "hello", "hi", "早上好", "晚上好", "晚安", "哈哈", "谢谢",
)


def classify_by_rules(query: str) -> Intent:
    normalized = query.lower()
    if any(keyword in normalized for keyword in CODE_KEYWORDS):
        return "code"
    if any(keyword in normalized for keyword in CHAT_KEYWORDS):
        return "chat"
    return "general"


def classify_with_llm(query: str) -> Intent:
    classifier = get_deepseek_model().with_structured_output(RouteDecision)
    decision = classifier.invoke(
        "请把用户问题分类：代码编程问题选 code，日常闲聊选 chat，其他问题选 general。\n"
        f"用户问题：{query}"
    )
    return decision.intent


def build_answer_prompt(query: str, intent: Intent) -> str:
    if intent == "code":
        instruction = "你是资深软件工程师，请清晰、准确地回答下面的编程问题："
    elif intent == "chat":
        instruction = "请用自然、友好的语气回复下面的闲聊："
    else:
        instruction = "请简洁、准确地回答下面的问题："
    return f"{instruction}\n{query}"


def generate_answer(query: str, intent: Intent) -> str:
    response = get_deepseek_model().invoke(build_answer_prompt(query, intent))
    return str(response.content)


def route_by_intent(state: RoutingState) -> str:
    return {
        "code": "handle_code",
        "chat": "handle_chat",
        "general": "handle_general",
    }[state["intent"]]


def classify_node(state: RoutingState) -> dict[str, str]:
    return {"intent": classify_with_llm(state["query"])}


def handle_code(state: RoutingState) -> dict[str, str]:
    return {"answer": generate_answer(state["query"], "code")}


def handle_chat(state: RoutingState) -> dict[str, str]:
    return {"answer": generate_answer(state["query"], "chat")}


def handle_general(state: RoutingState) -> dict[str, str]:
    return {"answer": generate_answer(state["query"], "general")}


builder = StateGraph(RoutingState)
builder.add_node("classify", classify_node)
builder.add_node("handle_code", handle_code)
builder.add_node("handle_chat", handle_chat)
builder.add_node("handle_general", handle_general)
builder.add_edge(START, "classify")
builder.add_conditional_edges("classify", route_by_intent)
builder.add_edge("handle_code", END)
builder.add_edge("handle_chat", END)
builder.add_edge("handle_general", END)
graph = builder.compile()


@router.post(
    "/rules/run",
    summary="规则路由：关键词匹配后分支处理",
    description=(
        "按关键词确定代码、闲聊或通用意图，再调用 DeepSeek 生成回答。"
        "这是确定性、低成本的路由示例；代码关键词优先于闲聊关键词。"
    ),
    response_model=RoutingResponse,
)
def run_rule_routing(req: RoutingRequest) -> RoutingResponse:
    intent = classify_by_rules(req.query)
    try:
        answer = generate_answer(req.query, intent)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return RoutingResponse(intent=intent, answer=answer)


@router.post(
    "/llm-python/run",
    summary="LLM 分类后用 Python 分支",
    description=(
        "先让 DeepSeek 以结构化结果识别意图，再用普通 Python 分支选择处理提示词。"
        "模型分类和回答生成各调用一次。"
    ),
    response_model=RoutingResponse,
)
def run_llm_python_routing(req: RoutingRequest) -> RoutingResponse:
    try:
        intent = classify_with_llm(req.query)
        log({'intentt': intent, 'stop': True})
        answer = generate_answer(req.query, intent)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return RoutingResponse(intent=intent, answer=answer)


@router.post(
    "/graph/run",
    summary="LangGraph 条件边路由",
    description=(
        "用 LangGraph StateGraph 执行同样的 LLM 意图分类与分支回答，"
        "适合需要显式工作流状态、扩展节点或检查运行轨迹的场景。"
    ),
    response_model=RoutingResponse,
)
def run_graph_routing(req: RoutingRequest) -> RoutingResponse:
    try:
        result = graph.invoke({"query": req.query})
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return RoutingResponse(intent=result["intent"], answer=result["answer"])
