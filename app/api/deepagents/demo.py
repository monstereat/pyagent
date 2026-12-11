"""A small Deep Agents harness: plan, delegate, use virtual files, summarize."""

from typing import Any

from deepagents import create_deep_agent
from deepagents.backends import StateBackend
from fastapi import APIRouter, HTTPException
from langchain.agents.middleware import TodoListMiddleware
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model
from .extra import sandbox_execute

router = APIRouter(prefix="/api/v1/deepagents", tags=["DeepAgents 学习 Demo"])


@tool
def lookup_architecture(topic: str) -> str:
    """获取本 Demo 内置的架构知识卡；适合核对 DeepAgents 的核心概念。"""
    cards = {
        "planning": "规划：TodoListMiddleware 暴露 write_todos，让 Agent 自己维护任务步骤。",
        "filesystem": "文件系统：StateBackend 在图状态中存放虚拟文件，供 ls/read_file/write_file 等工具使用。",
        "subagents": "子 Agent：主 Agent 用 task 委派独立任务，子 Agent 返回结果，避免全部过程进入主上下文。",
        "context": "上下文管理：长对话由摘要中间件压缩；文件可存放较长的中间结果。",
    }
    return cards.get(topic.lower(), "可查询：planning、filesystem、subagents、context。")


def build_agent():
    """Each request gets a fresh graph and ephemeral virtual filesystem."""
    return create_deep_agent(
        model=get_deepseek_model(),
        backend=StateBackend(),
        middleware=[TodoListMiddleware()],
        tools=[lookup_architecture, sandbox_execute],
        subagents=[
            {
                "name": "concept-researcher",
                "description": "梳理 DeepAgents 的关键概念和设计原因。",
                "system_prompt": "你是架构研究员。只分析概念、职责和取舍；不编造外部事实。",
                "tools": [lookup_architecture],
            },
            {
                "name": "reviewer",
                "description": "审查方案中的边界、遗漏和学习误区。",
                "system_prompt": "你是设计审查员。指出最重要的风险和需要验证的假设。",
            },
        ],
        system_prompt=(
            "你是 DeepAgents 学习导师。复杂任务先用 write_todos 规划；需要独立分析时用 task 委派；"
            "需要保存中间结果时使用虚拟文件工具，在 /notes/ 下写入并读回。"
            "lookup_architecture 仅提供本地知识卡，不是实时资料。"
            "需要执行命令时只能用 sandbox_execute，其容器不保留文件。"
            "最后用中文简要总结，并说明实际使用了哪些能力。"
        ),
    )


class DemoRequest(BaseModel):
    query: str = Field(
        default="分析 DeepAgents 如何通过规划、虚拟文件和子 Agent 处理复杂任务；把要点写入 /notes/summary.md，读回后总结。",
        min_length=1,
        max_length=2000,
    )


class ToolCall(BaseModel):
    name: str
    args: dict[str, Any]
    result: str | None = None


class DemoResponse(BaseModel):
    reply: str
    tool_calls: list[ToolCall]
    todos: list[dict[str, Any]]
    files: list[str]


def _text(content: Any) -> str:
    return content if isinstance(content, str) else str(content)


@router.post("/run", response_model=DemoResponse, summary="运行 DeepAgents 核心机制 Demo")
def run_demo(req: DemoRequest) -> DemoResponse:
    try:
        result = build_agent().invoke(
            {"messages": [{"role": "user", "content": req.query}]},
            config={"recursion_limit": 80},
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    calls: list[ToolCall] = []
    pending: dict[str, ToolCall] = {}
    for message in result["messages"]:
        if isinstance(message, AIMessage):
            for call in message.tool_calls:
                item = ToolCall(name=call["name"], args=call["args"])
                calls.append(item)
                pending[call["id"]] = item
        elif isinstance(message, ToolMessage) and message.tool_call_id in pending:
            pending[message.tool_call_id].result = _text(message.content)[:1000]

    return DemoResponse(
        reply=_text(result["messages"][-1].content),
        tool_calls=calls,
        todos=result.get("todos", []),
        files=sorted(result.get("files", {}).keys()),
    )
