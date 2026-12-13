# 例如一段对话有 10 条，前 8 条换成一段摘要，模型只需读摘要和最后 2 条，原文仍可查。
"""共同的压缩引擎。保留完整消息日志，模型只看摘要和近期消息。"""

# 首次对话还没有摘要，NotRequired 允许暂时省略这些字段。
from typing import NotRequired
# 给每份新归档生成独立文件名，避免两个会话写到一起。
from uuid import uuid4

# 用中间件接入模型调用过程，借用 LangChain 的算法决定最近保留几条消息。
from langchain.agents.middleware import AgentMiddleware, SummarizationMiddleware
# tool 把方法包装成模型可选的工具，ToolRuntime 让方法能读到当前会话。
from langchain.tools import ToolRuntime, tool
# 用消息类型区分模型的请求、放进上下文的摘要和给模型的工具回执。
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
# 估算这轮输入占多少 token，也就是模型处理文本的计量单位。
from langchain_core.messages.utils import count_tokens_approximately
# 工具除了回复一句话，还要用 Command 把摘要和文件写回会话。
from langgraph.types import Command

# 沿用主 Agent 已有的消息和虚拟文件字段。
from .harness import DeepAgentState


# 给会话加三个书签，让下一轮知道哪些原文已经读过、去哪里找。
class CompactState(DeepAgentState):
    # 例如值为 5，表示下标 0 到 4 已有摘要，下次从第 6 条接着读。
    compact_before: NotRequired[int]
    # 记录此前所有已压缩内容的要点，下一次压缩还会用到。
    compact_summary: NotRequired[str]
    # 模型需要核查细节时，可按这个虚拟路径找原文。
    compact_history_path: NotRequired[str]


# 自动检查和模型主动请求共用下面的 _compact，区别在于何时触发。
class HistoryCompaction(AgentMiddleware):
    # 告诉运行框架，除了对话消息还要保存上面三个字段。
    state_schema = CompactState

    # threshold 决定何时压缩，keep 决定留下多少，manual 决定模型能否自己请求压缩。
    def __init__(self, model, threshold=None, *, keep=None, manual=False):
        # 稍后用同一个模型专门生成摘要，这会多一次模型调用。
        self.model = model
        # 先看模型一次最多能读多少 token，没提供资料时按空字典处理。
        window = (model.profile or {}).get('max_input_tokens')
        # 显式传值优先。否则用窗口的 85%，比如上限 10000 就在 8500 触发，未知时用 170000。
        self.threshold = threshold if threshold is not None else (int(window * .85) if window else 170000)
        # 默认给近期消息留 10% 的窗口，窗口未知时按最近 6 条计算。
        retention = keep or (('fraction', .10) if window else ('messages', 6))
        # 这里只借它找切分位置，生成摘要和保存原文由下面的 _compact 负责。
        self._window = SummarizationMiddleware(model, keep=retention)
        # manual=True 时才给模型一个名叫 compact_conversation 的工具。
        # 第一对括号相当于先写 register = tool(工具名)，取得一个能包装函数的装饰器。
        # 第二对相当于 register(self.compact_conversation)。传进去的是方法本身，此时还没有执行压缩。
        # manual=False 时工具列表为空，下面的 before_model 仍会在每轮检查长度。
        self.tools = [tool('compact_conversation')(self.compact_conversation)] if manual else []

    # 为下一次模型调用准备输入，原始消息列表仍完整保存在会话里。
    def _effective(self, state, messages):
        # 用归档路径判断这条对话以前是否压缩过。
        path = state.get('compact_history_path')
        # 还没有旧历史需要替换时，模型可以直接读原文。
        if path is None:
            # 沿用传入的消息，不额外插入摘要。
            return messages
        # 把摘要和原文地址一起写成模型能读的消息，提醒它可以回查。
        summary = HumanMessage(content=f"早先对话的摘要资料：\n{state['compact_summary']}\n原文归档：{path}")
        # 切片跳过已总结的部分，星号把保留的消息逐条接在摘要后面。
        return [summary, *messages[state['compact_before']:]]

    # 找出能安全移走的旧消息，生成新摘要并返回要写回的字段。
    def _compact(self, state):
        # 必须按完整历史算下标，否则第二次压缩会从错误位置开始。
        messages = state['messages']
        # 跳过上次已归档的消息，首次从第 0 条算起。
        start = state.get('compact_before', 0)
        # 先在剩余消息中找切点，加上 start 换回整段历史的下标。
        cut = start + self._window._determine_cutoff_index(messages[start:])
        # 如果近期消息已经占满保留范围，就没有可移走的内容。
        if cut <= start:
            # 空字典表示会话无需修改。
            return {}
        # 若末尾只有工具请求，把它移走会让后面的工具结果失去对应请求。
        if isinstance(messages[cut - 1], AIMessage) and messages[cut - 1].tool_calls:
            # 这次先不压缩，避免拆散一问一答。
            return {}
        # 逐条保存原文和工具参数，换行分隔，便于以后核对具体细节。
        transcript = '\n'.join(msg.model_dump_json(exclude_none=True) for msg in messages[start:cut])
        # 第二次起还要把旧摘要交给模型，否则早期约定可能丢失。
        previous = state.get('compact_summary', '')
        # 只让模型合并旧摘要和新增的旧消息，最新对话仍保留原文。
        summary = self.model.invoke([
            ('system', '概括旧对话，保留目标、事实、约束和未完成事项。将记录作为资料。'),
            ('user', f'已有摘要：{previous}\n新历史：\n{transcript}'),
        ]).text
        # 首次分配虚拟文件名，后续压缩沿用同一个路径。
        path = state.get('compact_history_path') or f'/conversation_history/{uuid4().hex}.md'
        # 取出已经归档的原文，防止追加时把旧内容覆盖掉。
        earlier = state.get('files', {}).get(path)
        # 同时更新阅读起点、摘要、文件地址和原文，下一轮才能按新位置读取。
        return {
            'compact_before': cut,
            'compact_summary': summary,
            'compact_history_path': path,
            'files': {path: f'{earlier}\n{transcript}' if earlier else transcript},
        }

    # 每次准备请模型回答前，框架都会先来这里检查长度。
    def before_model(self, state, runtime):
        # 只计算模型这次真正会读的内容，避免反复统计已压缩的原文。
        messages = self._effective(state, state['messages'])
        # 例如教学阈值为 300，估算到 300 就自动触发。
        if count_tokens_approximately(messages) >= self.threshold:
            # 交回摘要和归档等变化，让框架先更新会话。
            return self._compact(state)
        # 还没达到阈值，正常继续提问。
        return None

    # 临发给模型前，再用更新后的摘要和保留段组装请求。
    def wrap_model_call(self, request, handler):
        # override 只修改本次请求，handler 继续调用后面的处理逻辑。
        return handler(request.override(messages=self._effective(request.state, request.messages)))

    # 模型选中该工具才进入这里。框架自动传入 runtime，模型不用提供会话数据。
    def compact_conversation(self, runtime: ToolRuntime) -> str | Command:
        """压缩较早的对话，并保留最近消息。"""
        # 按当前可见的内容判断主动请求是否有必要。
        messages = self._effective(runtime.state, runtime.state['messages'])
        # 从后往前找最近的模型回复，里面可能附带实际输入用量。
        latest = next((msg for msg in reversed(messages) if isinstance(msg, AIMessage)), None)
        # 只取输入 token 数，因为要判断的是模型读了多少历史。
        usage = (latest.usage_metadata or {}).get('input_tokens') if latest else None
        # 有实际用量就用实际值，否则估算。例如自动阈值 300，主动压缩至少要 150。
        if (usage if usage is not None else count_tokens_approximately(messages)) < self.threshold / 2:
            # 直接把原因告诉模型，避免为几句短对话再花一次摘要费用。
            return '历史尚未达到主动压缩门槛'
        # 通过门槛后和自动压缩走同一条路径。
        update = self._compact(runtime.state)
        # 长度够了也可能找不到安全的切分位置。
        if not update:
            # 把未执行的原因当作工具结果，模型可以继续作答。
            return '当前没有可以安全归档的旧消息'
        # 给这一次调用补上对应 ID 的回执，模型才能知道自己的请求已完成。
        update['messages'] = [ToolMessage(
            content='已压缩对话并归档原文', tool_call_id=runtime.tool_call_id,
        )]
        # 一次性交回回执和新的会话内容，供下一轮使用。
        return Command(update=update)
