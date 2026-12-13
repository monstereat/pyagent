# 先从底部 build_learning_agent 看组装过程，再沿 task 看子任务怎样带回结果。
"""参考 DeepAgents 的图装配和 task 路径，实现可在本目录读完的教学版。"""

# 将子任务的结构化结论转成可放进工具消息的文本。
import json
# 用字典合并操作把新增文件并入旧文件表。
from operator import or_
# Annotated 可给字段指定合并办法，NotRequired 允许一开始没有文件。
from typing import Annotated, NotRequired

# 用 LangChain 搭建模型提出请求、工具执行、模型继续回答的循环。
from langchain.agents import create_agent
# 借用现有会话结构和执行前的检查入口。
from langchain.agents.middleware import AgentMiddleware, AgentState
# 从工具运行环境读取父任务状态和本次调用 ID。
from langchain.tools import ToolRuntime
# 识别模型请求与工具回复，修复时用删除标记替换旧列表。
from langchain_core.messages import AIMessage, RemoveMessage, ToolMessage
# 把同步和异步实现放在同一个可调用工具下。
from langchain_core.tools import StructuredTool
# 让工具一次返回消息和其他需要修改的字段。
from langgraph.types import Command
# 配合 RemoveMessage 指明要替换整段旧列表，避免历史重复。
from langgraph.graph.message import REMOVE_ALL_MESSAGES

# 默认把文件放在会话里，并生成模型能调用的读写工具。
from .backends import StateBackend, file_tools
# 项目的调试日志入口。
from app.debug import log


# 在已有消息之外，让主任务和子任务能交换文件。
class DeepAgentState(AgentState):
    # or_ 合并新旧字典。例如新写 b 时保留原来的 a，同名路径采用新值。
    files: NotRequired[Annotated[dict[str, str], or_]]


# 上次运行若在工具执行中断开，下次提问前先补齐缺失的工具回复。
class RepairToolHistory(AgentMiddleware):
    """新一轮开始前，为历史里缺失响应的工具补一条失败消息。"""

    # 修复只需要消息，不依赖某个 Agent 实例。
    @staticmethod
    # 检查每个工具请求是否都有对应 ID 的回执。
    def _repair(messages):
        # 先收集已有回复的 ID，避免给成功调用重复补消息。
        answered = {msg.tool_call_id for msg in messages if isinstance(msg, ToolMessage)}
        # 另建列表，便于把缺少的回执插在原请求后。
        repaired = []
        # 按原有对话顺序检查，不能随意打乱问答。
        for message in messages:
            # 先保留原消息，稍后才可能补一条错误说明。
            repaired.append(message)
            # 只有模型的消息可能提出工具调用。
            if not isinstance(message, AIMessage):
                # 用户问题和工具回执原样保留即可。
                continue
            # 参数格式有误的调用也可能有 ID，同样要核对。
            for call in (*message.tool_calls, *message.invalid_tool_calls):
                # 取调用编号，用名称会混淆两次同名调用。
                call_id = call.get('id')
                # 只处理有编号且从未收到回复的请求。
                if call_id and call_id not in answered:
                    # 补一条明确的失败回执，不能让模型误以为工具已经成功执行。
                    repaired.append(ToolMessage(
                        '历史工具调用未完成，未记录结果。',
                        name=call.get('name'), tool_call_id=call_id, status='error',
                    ))
        # 长度变了说明确实插入了回执。
        if len(repaired) != len(messages):
            # 先清掉旧列表再放入修复版，否则默认的追加规则会重复写入旧消息。
            return {'messages': [RemoveMessage(id=REMOVE_ALL_MESSAGES), *repaired]}
        # 没有缺口就让框架沿用现有历史。
        return None

    # 同步运行进入主循环之前检查历史。
    def before_agent(self, state, runtime):
        # 只交给修复函数消息部分，不动文件和其他状态。
        return self._repair(state['messages'])

    # 异步入口也要处理上一次中断的请求。
    async def abefore_agent(self, state, runtime):
        # 这一步只遍历内存列表，无需等待网络结果。
        return self._repair(state['messages'])


# 把多个不同专长的子 Agent 包装成主模型看到的一个 task 工具。
def _task_tool(model, specs, state_schema, backend, store, parent_tools):
    # 复制配置，避免补充默认助手时改到调用方的原列表。
    specs = list(specs)
    # 如果调用方已经定义通用助手，就尊重它的配置。
    if not any(spec['name'] == 'general-purpose' for spec in specs):
        # 其他情况补一个通用助手，接手没有专门角色的任务。
        specs.append({
            'name': 'general-purpose', 'description': '处理独立的通用任务并汇报结论',
            'system_prompt': '独立完成委派任务。最终回答应包含调用方需要的完整结论。',
            'tools': parent_tools,
        })
    # 按名字建立索引。优先用预先搭好的子 Agent，否则用配置现场创建。
    children = {
        # 调用方准备好工作流时直接复用它，例如自定义状态实验中的研究子图。
        spec['name']: spec.get('runnable') or create_agent(
            # 允许子任务选用单独的模型。默认的通用助手沿用父任务提供的工具清单。
            spec.get('model', model), tools=spec.get('tools', []) if spec['name'] == 'general-purpose'
            # 专门角色从文件工具起步，再加自己的工具，例如研究员的知识卡查询。
            else [*file_tools(backend), *spec.get('tools', [])],
            system_prompt=spec['system_prompt'], state_schema=state_schema, store=store,
        )
        for spec in specs
    }
    # 把角色名和职责写进工具介绍，让主模型知道该选谁。
    descriptions = '\n'.join(f"{spec['name']}: {spec['description']}" for spec in specs)
    # 只共享文件和额外声明的字段，父任务的整段聊天留在父任务里。
    shared = {'files'} | (state_schema.__annotations__.keys() - DeepAgentState.__annotations__.keys())

    # 为一次委派准备独立的对话起点。
    def child_input(description, runtime):
        # 从父任务挑出实际存在的共享字段。
        state = {key: runtime.state[key] for key in shared if key in runtime.state}
        # 子任务收到的第一条问题就是任务描述，不会重读父任务的所有对话。
        return {**state, 'messages': [('user', description)]}

    # 子任务结束后筛选需要带回父任务的结果。
    def project(result, inputs, runtime):
        # 只回写发生过变化的业务字段，避免用旧值冲掉别人的更新。
        update = {key: result[key] for key in shared - {'files'}
                  if key in result and result[key] != inputs.get(key)}
        # 按路径比较内容，只挑子任务新建或改动的文件。
        files = {key: value for key, value in result.get('files', {}).items()
                 if value != inputs.get('files', {}).get(key)}
        # 没有改文件就不用更新父任务的文件表。
        if files:
            # 文件交给上面的 or_ 合并，不用整个替换。
            update['files'] = files
        # 先检查子任务有没有按约定格式交付结果。
        structured = result.get('structured_response')
        # 有结构化结果时优先保留字段名称和层次。
        if structured is not None:
            # Pydantic 对象用自己的序列化方法，普通数据交给 json。
            content = structured.model_dump_json() if hasattr(structured, 'model_dump_json') else json.dumps(structured)
        # 子任务只给文字时，从对话中找它的最终结论。
        else:
            # 倒序找最后一条非空模型回复，跳过中间工具消息。
            content = next((msg.text.rstrip() for msg in reversed(result['messages'])
                            if isinstance(msg, AIMessage) and msg.text.strip()), '')
        # 父模型只收到一次 task 回执，用原调用 ID 把结论对上号。
        update['messages'] = [ToolMessage(content, tool_call_id=runtime.tool_call_id)]
        # 让父任务在收到结论的同时拿到修改过的文件和业务字段。
        return Command(update=update)

    # 同步入口接收任务说明和目标角色，运行环境由框架注入。
    def task(description: str, subagent_type: str, runtime: ToolRuntime) -> str | Command:
        # 先检查模型写的名字是否对应已注册的助手。
        if subagent_type not in children:
            # 给模型候选名称，下一轮有机会改正。
            return f'未知子 Agent。可选名称：{", ".join(children)}'
        # 按共享规则准备这次子任务的输入。
        inputs = child_input(description, runtime)
        # 等待子任务完成，再把结果与原输入比较，提取改动。
        return project(children[subagent_type].invoke(inputs), inputs, runtime)

    # 异步入口也要等子任务返回，只是等待时可以处理其他工作。
    async def atask(description: str, subagent_type: str, runtime: ToolRuntime) -> str | Command:
        # 无效角色无需发起模型请求。
        if subagent_type not in children:
            # 把可用的名字作为工具回复交还模型。
            return f'未知子 Agent。可选名称：{", ".join(children)}'
        # 和同步入口一样，隔离父子两段聊天。
        inputs = child_input(description, runtime)
        # await 等到结果再回写，因此这里并非提交后立即返回的后台任务。
        return project(await children[subagent_type].ainvoke(inputs), inputs, runtime)

    # 对外统一叫 task，框架按运行方式选 task 或 atask。
    return StructuredTool.from_function(
        # 同一个工具名背后有两种实现，支持同步等待和异步等待。
        func=task, coroutine=atask, name='task',
        description='把独立任务交给一个子 Agent。可选子 Agent：\n' + descriptions,
    )


# 本地 Demo 的装配入口，决定模型能用哪些工具和中间件。
def build_learning_agent(
    # 星号表示调用时必须写明参数名，避免把工具列表误传到模型的位置。
    *, model, tools=(), backend=None, subagents=(), middleware=(),
    # 系统提示指导模型怎么做，state_schema 规定运行时记什么，response_format 规定最终交什么。
    system_prompt='', state_schema=DeepAgentState, response_format=None,
    # checkpointer 让同一个线程接着执行，store 让不同线程访问同一份资料。
    checkpointer=None, store=None, excluded_tools=(), tool_descriptions=None,
):
    # 未指定保存位置时，文件只放在图状态里。
    backend = backend if backend is not None else StateBackend()
    # 先收集文件工具和调用方提供的业务工具。
    available = [*file_tools(backend), *tools]
    # 没指定新说明时，沿用工具本来的描述。
    overrides = tool_descriptions or {}
    # 排除不想给模型看的工具，改说明时复制对象，避免影响其他 Agent。
    visible = [
        # 例如只改本轮知识卡的介绍，不影响其他请求正在使用的原工具。
        item.model_copy(update={'description': overrides[item.name]}) if item.name in overrides else item
        # 即使代码里已经注册，被排除的能力也不会出现在这份清单里。
        for item in available if item.name not in excluded_tools
    ]
    # 只有配置了子任务且允许委派时才提供 task。
    if subagents and 'task' not in excluded_tools:
        # 先复制现有工具再加入 task，避免默认助手拿到可反复委派自己的工具。
        visible.append(_task_tool(model, subagents, state_schema, backend, store, visible.copy()))
    # 把选好的工具交给 LangChain，先修复残缺历史，再运行各示例指定的中间件。
    return create_agent(
        model, tools=visible, middleware=[RepairToolHistory(), *middleware], system_prompt=system_prompt,
        state_schema=state_schema, response_format=response_format,
        checkpointer=checkpointer, store=store,
    )
