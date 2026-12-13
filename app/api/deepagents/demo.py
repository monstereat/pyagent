# 先从 run_demo 看一次请求，再回到 build_agent 看模型可以选择哪些工具。
"""A small Deep Agents harness: plan, delegate, use virtual files, summarize."""

# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any

# 用本项目的装配函数把模型、工具和中间件组合为可运行的 Agent。
from .harness import build_learning_agent
# 让模型在本次对话的状态里保存文件，无需接触真实磁盘。
from .backends import StateBackend
# 让较长的旧对话先变成摘要，为新问题留出空间。
from .compaction import HistoryCompaction
# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 给模型提供 write_todos 工具，记录计划和完成情况。
from langchain.agents.middleware import TodoListMiddleware
# 根据消息类型区分助手提出的请求和工具返回的结果。
from langchain_core.messages import AIMessage, ToolMessage
# 用装饰器把普通函数公开给模型，函数参数决定模型需要填写什么。
from langchain_core.tools import tool
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model
# 需要执行命令时交给临时容器，并把输出返回模型。
from .extra import sandbox_execute
# 项目提供的调试日志入口。
from app.debug import log

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(prefix="/api/v1/deepagents", tags=["DeepAgents 学习 Demo"])


# 注册后模型可以用工具名查询架构知识。
@tool
# 按主题查教学资料，内容来自代码里的固定示例。
def lookup_architecture(topic: str) -> str:
    """获取本 Demo 内置的架构知识卡；适合核对 DeepAgents 的核心概念。"""
    # 把常见问题的关键词和解释放在一起，避免为查概念访问网络。
    cards = {
        "planning": "规划：TodoListMiddleware 暴露 write_todos，让 Agent 自己维护任务步骤。",
        "filesystem": "文件系统：StateBackend 在图状态中存放虚拟文件，供 ls/read_file/write_file 等工具使用。",
        "subagents": "子 Agent：主 Agent 用 task 委派独立任务，子 Agent 返回结果，避免全部过程进入主上下文。",
        "context": "上下文管理：长对话由摘要中间件压缩；文件可存放较长的中间结果。",
    }
    # 统一按小写查找，找不到时告诉模型可以换哪些词。
    return cards.get(topic.lower(), "可查询：planning、filesystem、subagents、context。")


# 每次请求单独搭建执行流程，避免上一次的笔记混入本次任务。
def build_agent():
    """每次请求都创建一张图，文件只在该次执行的状态中。"""
    # 主任务和摘要步骤复用同一个模型对象。
    model = get_deepseek_model()
    # 下方把规划、存文件、查资料和委派组合起来，实际用哪个由模型决定。
    return build_learning_agent(
        # 这一步提供负责理解问题和选择工具的模型。
        model=model,
        # /notes/ 是本次运行里的虚拟目录，换一次请求就没有这些文件。
        backend=StateBackend(),
        # 规划工具让模型维护步骤，压缩中间件在每次请求模型前检查历史长度。
        middleware=[TodoListMiddleware(), HistoryCompaction(model)],
        # 额外提供两项能力，一项查固定知识卡，一项在容器内执行命令。
        tools=[lookup_architecture, sandbox_execute],
        # 每个角色都有自己的说明，主模型用 task 指定要找哪一位。
        subagents=[
            {
                # 这个名字要填进 task 的 subagent_type 参数。
                "name": "concept-researcher",
                # 主模型根据这段说明选择是否把任务交给该角色。
                "description": "梳理 DeepAgents 的关键概念和设计原因。",
                # 被选中的子模型用这段要求限定自己的工作范围。
                "system_prompt": "你是架构研究员。只分析概念、职责和取舍；不编造外部事实。",
                # 研究员除了默认文件工具，还能自己查询本地知识卡。
                "tools": [lookup_architecture],
            },
            {
                # 第二个角色负责挑错，适合放在方案初稿完成之后。
                "name": "reviewer",
                # 主模型根据这段说明选择是否把任务交给该角色。
                "description": "审查方案中的边界、遗漏和学习误区。",
                # 被选中的子模型用这段要求限定自己的工作范围。
                "system_prompt": "你是设计审查员。指出最重要的风险和需要验证的假设。",
            },
        ],
        # 下面相邻的字符串会自动连成一段话。它指导主模型做选择，不保证每次都调用全部工具。
        system_prompt=(
            "你是 DeepAgents 学习导师。复杂任务先用 write_todos 规划；需要独立分析时用 task 委派；"
            "需要保存中间结果时使用虚拟文件工具，在 /notes/ 下写入并读回。"
            "lookup_architecture 仅提供本地知识卡，不是实时资料。"
            "需要执行命令时只能用 sandbox_execute，其容器不保留文件。"
            "最后用中文简要总结，并说明实际使用了哪些能力。"
        ),
    )


# 约定 Swagger 里要提交的问题格式。
class DemoRequest(BaseModel):
    # 提供一个能同时练习拆任务和读写笔记的问题，也限制输入长度。
    query: str = Field(
        default="分析 DeepAgents 如何通过规划、虚拟文件和子 Agent 处理复杂任务；把要点写入 /notes/summary.md，读回后总结。",
        min_length=1,
        max_length=2000,
    )


# 把分散在两条消息中的请求和结果整理成一条可读记录。
class ToolCall(BaseModel):
    # 模型选择了哪个工具，例如 read_file。
    name: str
    # 保留原参数，方便核对模型到底读了哪个路径。
    args: dict[str, Any]
    # 先记请求，等匹配到工具回执后再填结果。
    result: str | None = None


# 把最终答案和执行证据分开展示。
class DemoResponse(BaseModel):
    # 用户最后看到的文字回答。
    reply: str
    # 可按顺序检查模型实际请求过哪些工具。
    tool_calls: list[ToolCall]
    # 规划工具维护的步骤及完成情况。
    todos: list[dict[str, Any]]
    # 只展示虚拟路径，避免把文件全文重复塞进响应。
    files: list[str]


# 将不同消息格式统一为接口能展示的文本。
def _text(content: Any) -> str:
    # 普通文本直接使用，其他内容转为可读的字符串。
    return content if isinstance(content, str) else str(content)


@router.post(
    "/run", response_model=DemoResponse,
    summary="AI 怎么把一个大问题拆成几件小事？",
    description=(
        "让 AI 先列计划、找助手研究，再保存笔记，看看这几件事怎样接起来。\n\n"
        "在 `tool_calls` 里找 `write_todos`、`task` 和文件读写记录，再对照 `todos` 和 `files`。模型可能只选其中几项。\n\n"
        "源码入口 `demo.py → build_agent`。"
    ),
)
# 学会追踪一次分工。用户只问了一次，为什么程序会接连调用好几个工具？
# 模型先选工具，程序执行后把结果发回去。比如助手查完资料，主模型才能把结论写进笔记。
# 先看 build_agent 给了模型哪些工具，再看下面怎样用调用 ID 把每个请求和结果配成一对。
def run_demo(req: DemoRequest) -> DemoResponse:
    # 把运行期间抛出的服务错误转成 HTTP 响应。
    try:
        # 将问题作为用户消息交给执行图，限制最多推进的步数。
        result = build_agent().invoke(
            {"messages": [{"role": "user", "content": req.query}]},
            # 图里每次从模型转到工具都会推进步骤，设上限以防反复调用。
            config={"recursion_limit": 80},
        )
    # 运行所需的服务或配置可能暂时不可用。
    except RuntimeError as exc:
        # 把服务不可用的原因放进响应，方便检查运行配置。
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    # 按模型提出调用的顺序保存记录。
    calls: list[ToolCall] = []
    # 用唯一 ID 找到对应的记录，连续读两个文件也不会弄混。
    pending: dict[str, ToolCall] = {}
    # 一次遍历即可把模型请求与随后出现的工具回复配对。
    for message in result["messages"]:
        # 先看模型有没有要求执行工具。
        if isinstance(message, AIMessage):
            # 模型一次可以要求做几件事，每个请求都要留记录。
            for call in message.tool_calls:
                # 这时只知道名字和参数，还没有结果。
                item = ToolCall(name=call["name"], args=call["args"])
                # 保留它在本轮调用中的位置。
                calls.append(item)
                # 让列表和索引指向同一个对象，稍后填结果时列表也能看到。
                pending[call["id"]] = item
        # 只给找得到原请求的工具回复配对。
        elif isinstance(message, ToolMessage) and message.tool_call_id in pending:
            # 结果最多展示前 1000 个字符，长文件在这里看到的是预览。
            pending[message.tool_call_id].result = _text(message.content)[:1000]

    # 取最后一条消息作答，并附上调用、计划和文件清单。
    return DemoResponse(
        # 最后一条消息通常是模型给用户的总结。
        reply=_text(result["messages"][-1].content),
        # 用整理好的记录展示调用参数和结果。
        tool_calls=calls,
        # 没有实际调用规划工具时返回空列表。
        todos=result.get("todos", []),
        # 按路径排序，便于和工具调用中的文件名核对。
        files=sorted(result.get("files", {}).keys()),
    )
