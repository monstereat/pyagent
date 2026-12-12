# 组装基本 Agent，返回模型回答、工具轨迹、待办和虚拟文件列表。
"""A small Deep Agents harness: plan, delegate, use virtual files, summarize."""

# 从 `typing` 导入 `Any`。
from typing import Any

# 从 `deepagents` 导入 `create_deep_agent`。
from deepagents import create_deep_agent
# 从 `deepagents.backends` 导入 `StateBackend`。
from deepagents.backends import StateBackend
# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `langchain.agents.middleware` 导入 `TodoListMiddleware`。
from langchain.agents.middleware import TodoListMiddleware
# 从 `langchain_core.messages` 导入 `AIMessage`、`ToolMessage`。
from langchain_core.messages import AIMessage, ToolMessage
# 从 `langchain_core.tools` 导入 `tool`。
from langchain_core.tools import tool
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model
# 从 `.extra` 导入 `sandbox_execute`。
from .extra import sandbox_execute

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(prefix="/api/v1/deepagents", tags=["DeepAgents 学习 Demo"])


# 将普通函数注册为可由模型调用的工具。
@tool
# 定义函数 `lookup_architecture`，读取本地架构知识卡。
def lookup_architecture(topic: str) -> str:
    # 文档字符串，说明当前类或函数的职责。
    """获取本 Demo 内置的架构知识卡；适合核对 DeepAgents 的核心概念。"""
    # 将按下列键值组装字典保存到 `cards`。
    cards = {
        # 在当前字典中设置`planning`：本行定义的文本。
        "planning": "规划：TodoListMiddleware 暴露 write_todos，让 Agent 自己维护任务步骤。",
        # 在当前字典中设置`filesystem`：本行定义的文本。
        "filesystem": "文件系统：StateBackend 在图状态中存放虚拟文件，供 ls/read_file/write_file 等工具使用。",
        # 在当前字典中设置子 Agent 配置：本行定义的文本。
        "subagents": "子 Agent：主 Agent 用 task 委派独立任务，子 Agent 返回结果，避免全部过程进入主上下文。",
        # 在当前字典中设置上下文：文本 `上下文管理：长对话由摘要中间件压缩；文件可存放较长的中间结果。`。
        "context": "上下文管理：长对话由摘要中间件压缩；文件可存放较长的中间结果。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    }
    # 向调用方返回按键读取字典值，缺少该键时使用默认值。
    return cards.get(topic.lower(), "可查询：planning、filesystem、subagents、context。")


# 定义函数 `build_agent`。
def build_agent():
    # 文档字符串，说明当前类或函数的职责。
    """Each request gets a fresh graph and ephemeral virtual filesystem."""
    # 向调用方返回把模型、工具与中间件装配为可执行的图。
    return create_deep_agent(
        # 传入模型：取得项目配置的 DeepSeek 模型对象。
        model=get_deepseek_model(),
        # 传入文件后端：使用图状态中的虚拟文件存储。
        backend=StateBackend(),
        # 传入`middleware`：构造列表。
        middleware=[TodoListMiddleware()],
        # 传入工具列表：构造列表。
        tools=[lookup_architecture, sandbox_execute],
        # 传入子 Agent 配置：构造列表。
        subagents=[
            # 按下列键值组装字典。
            {
                # 在当前字典中设置名称：文本 `concept-researcher`。
                "name": "concept-researcher",
                # 在当前字典中设置供文档或模型阅读的说明：文本 `梳理 DeepAgents 的关键概念和设计原因。`。
                "description": "梳理 DeepAgents 的关键概念和设计原因。",
                # 在当前字典中设置系统提示词：文本 `你是架构研究员。只分析概念、职责和取舍；不编造外部事实。`。
                "system_prompt": "你是架构研究员。只分析概念、职责和取舍；不编造外部事实。",
                # 在当前字典中设置工具列表：构造列表。
                "tools": [lookup_architecture],
            # 结束当前参数列表或数据容器，回到外层表达式。
            },
            # 按下列键值组装字典。
            {
                # 在当前字典中设置名称：文本 `reviewer`。
                "name": "reviewer",
                # 在当前字典中设置供文档或模型阅读的说明：文本 `审查方案中的边界、遗漏和学习误区。`。
                "description": "审查方案中的边界、遗漏和学习误区。",
                # 在当前字典中设置系统提示词：文本 `你是设计审查员。指出最重要的风险和需要验证的假设。`。
                "system_prompt": "你是设计审查员。指出最重要的风险和需要验证的假设。",
            # 结束当前参数列表或数据容器，回到外层表达式。
            },
        # 结束当前参数列表或数据容器，回到外层表达式。
        ],
        # 传入系统提示词：本行定义的文本。
        system_prompt=(
            # 本行定义的文本。
            "你是 DeepAgents 学习导师。复杂任务先用 write_todos 规划；需要独立分析时用 task 委派；"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "需要保存中间结果时使用虚拟文件工具，在 /notes/ 下写入并读回。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "lookup_architecture 仅提供本地知识卡，不是实时资料。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "需要执行命令时只能用 sandbox_execute，其容器不保留文件。"
            # 延续上面的表达式，将本行参数或数据一起交给当前操作。
            "最后用中文简要总结，并说明实际使用了哪些能力。"
        # 结束当前参数列表或数据容器，回到外层表达式。
        ),
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 声明 `DemoRequest`，为 FastAPI 校验数据并生成文档结构。
class DemoRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(
        # 传入缺省时使用的值：本行定义的文本。
        default="分析 DeepAgents 如何通过规划、虚拟文件和子 Agent 处理复杂任务；把要点写入 /notes/summary.md，读回后总结。",
        # 传入最小长度：`1`。
        min_length=1,
        # 传入最大长度：`2000`。
        max_length=2000,
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 声明 `ToolCall`，为 FastAPI 校验数据并生成文档结构。
class ToolCall(BaseModel):
    # 声明名称的类型。
    name: str
    # 声明工具参数的类型。
    args: dict[str, Any]
    # 声明结果的类型，初始值由空值 `None`给出。
    result: str | None = None


# 声明 `DemoResponse`，为 FastAPI 校验数据并生成文档结构。
class DemoResponse(BaseModel):
    # 声明最终回答的类型。
    reply: str
    # 声明工具工具调用列表的类型。
    tool_calls: list[ToolCall]
    # 声明待办列表的类型。
    todos: list[dict[str, Any]]
    # 声明`files`的类型。
    files: list[str]


# 定义函数 `_text`。
def _text(content: Any) -> str:
    # 向调用方返回`content if isinstance(content, str) else str(content)`。
    return content if isinstance(content, str) else str(content)


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/run", response_model=DemoResponse, summary="运行 DeepAgents 核心机制 Demo")
# 定义函数 `run_demo`。
def run_demo(req: DemoRequest) -> DemoResponse:
    # 尝试执行下方逻辑，发生异常时转交对应处理分支。
    try:
        # 将同步运行已装配的图或工具保存到 `result`。
        result = build_agent().invoke(
            # 在当前字典中设置消息列表：构造列表。
            {"messages": [{"role": "user", "content": req.query}]},
            # 传入`config`：按下列键值组装字典。
            config={"recursion_limit": 80},
        # 结束当前参数列表或数据容器，回到外层表达式。
        )
    # 捕获 `RuntimeError`，按此分支处理。
    except RuntimeError as exc:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # 声明工具调用列表的类型，初始值由构造列表给出。
    calls: list[ToolCall] = []
    # 声明待处理项的类型，初始值由按下列键值组装字典给出。
    pending: dict[str, ToolCall] = {}
    # 遍历 `result['messages']`，当前元素赋给 `message`。
    for message in result["messages"]:
        # 只有满足 `isinstance(message, AIMessage)` 才进入此分支。
        if isinstance(message, AIMessage):
            # 遍历 `message.tool_calls`，当前元素赋给 `call`。
            for call in message.tool_calls:
                # 将调用 `ToolCall`保存到 `item`。
                item = ToolCall(name=call["name"], args=call["args"])
                # 把元素追加到列表或事件日志。
                calls.append(item)
                # 将当前元素保存到 `pending[call['id']]`。
                pending[call["id"]] = item
        # 只有满足 `isinstance(message, ToolMessage) and message.tool_call_id in pending` 才进入此分支。
        elif isinstance(message, ToolMessage) and message.tool_call_id in pending:
            # 将从调用 `_text`取`:1000`保存到 `pending[message.tool_call_id].result`。
            pending[message.tool_call_id].result = _text(message.content)[:1000]

    # 向调用方返回调用 `DemoResponse`。
    return DemoResponse(
        # 传入最终回答：调用 `_text`。
        reply=_text(result["messages"][-1].content),
        # 传入工具工具调用列表：工具调用列表。
        tool_calls=calls,
        # 传入待办列表：从结果读取待办列表。
        todos=result.get("todos", []),
        # 传入`files`：返回排序后的新列表。
        files=sorted(result.get("files", {}).keys()),
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
