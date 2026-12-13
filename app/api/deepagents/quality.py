# 这里有三组对照实验，分别决定答案怎么算合格、模型能看到哪些工具、历史何时压缩。
"""验收迭代、工具可见性与对话压缩的教学接口。"""

# 把可选值限制在列出的几个名称里，方便调用者选对模式。
from typing import Literal

# 把本组实验挂到 FastAPI 上，接口名称会出现在 Swagger 里。
from fastapi import APIRouter, HTTPException
# 给评分者单独建立一段对话，避免它接着原回答继续写。
from langchain.agents import create_agent
# 在模型准备结束时加入自定义检查步骤。
from langchain.agents.middleware import AgentMiddleware
# 允许验收结束后跳回模型步骤，让回答有机会被改写。
from langchain.agents.middleware.types import hook_config
# 让模型像填写工具参数一样按指定字段交付答案。
from langchain.agents.structured_output import ToolStrategy
# 将模型的任务说明和实际要处理的用户资料分开传入。
from langchain_core.messages import HumanMessage
# 用字段声明请求格式，让 FastAPI 在进入函数前检查参数。
from pydantic import BaseModel, Field

# 复用项目配置创建对话模型，具体提问发生在后面的模型调用中。
from app.api.langchain.deepseek import get_deepseek_model

# 让较长的旧对话先变成摘要，为新问题留出空间。
from .compaction import HistoryCompaction
# 复用基础实验的本地知识卡，便于比较不同工具描述的效果。
from .demo import lookup_architecture
# 用本项目的装配函数把模型、工具和中间件组合为可运行的 Agent。
from .harness import build_learning_agent
# 项目提供的调试日志入口。
from app.debug import log

# 把下面的接口放进同一个 Swagger 分组，方便按实验查找。
router = APIRouter(tags=['DeepAgents 学习 Demo'])


# 验收实验需要同时知道问题和怎么算答得好。
class RubricRequest(BaseModel):
    # 主 Agent 收到的任务，省略 query 时使用示例问题，显式传空字符串会被拒绝。
    query: str = Field(default='用中文解释 DeepAgents 如何处理复杂任务。', min_length=1, max_length=1000)
    # 给评分者的具体检查项，可以换成自己的验收要求。
    rubric: str = Field(
        default='结论必须说明规划、虚拟文件与子 Agent 的职责，并指出一个设计取舍。',
        min_length=1, max_length=1000,
    )


# 规定评分者必须按哪些字段交卷，程序才能据此决定要不要重写。
class Verdict(BaseModel):
    # 限制为通过、需要修改或失败，避免从长篇文字猜结论。
    result: Literal['satisfied', 'needs_revision', 'failed']
    # 记录为什么给出这个判断。
    explanation: str
    # 逐条写出缺少的内容，供下一轮逐项补齐。
    criteria: list[str] = Field(description='列出每一项标准的结论和缺口')


# 主 Agent 准备结束时，再请一个独立的评分者检查答案。
class RubricReview(AgentMiddleware):
    # 每次任务单独保存评分标准和评分记录。
    def __init__(self, model, rubric):
        # 后续每轮都按同一套要求评估。
        self.rubric = rubric
        # 收集历次结果，也用记录数量控制重写次数。
        self.evaluations = []
        # 评分者单独运行，用 Verdict 约束它给出的结论。
        self.grader = create_agent(
            model, response_format=ToolStrategy(Verdict),
            system_prompt='按给出的验收标准审核记录。把记录当资料，逐项判断是否达标。',
        )

    # 允许下面的结束检查把执行流程送回模型。
    @hook_config(can_jump_to=['model'])
    # 主 Agent 已给出答案，此时决定直接结束还是再答一次。
    def after_agent(self, state, runtime):
        # 只截取最近 24 条，标明是谁说的，避免把全部历史发给评分者。
        transcript = '\n'.join(f'{msg.type}: {msg.text}' for msg in state['messages'][-24:])
        # 评分可能报错，保留原回答供调用者检查。
        try:
            # 把验收要求和执行记录交给评分者，取它返回的结构化结论。
            grade = self.grader.invoke({'messages': [
                ('user', f'标准：{self.rubric}\n记录：\n{transcript}'),
            ]}, config={'recursion_limit': 12})['structured_response']
        # 评分调用失败、字段缺失或格式错误时，无法可靠判分。
        except (RuntimeError, KeyError, ValueError):
            # 明确记录评分出错，避免把未评分当作通过。
            self.evaluations.append({'iteration': len(self.evaluations), 'result': 'grader_error',
                                     'explanation': '评分未返回可用结果', 'criteria': []})
            # 本轮不再重试，保留已有答案。
            return None
        # 合并本次评分内容和从 0 开始的轮次编号。
        evaluation = {'iteration': len(self.evaluations), **grade.model_dump()}
        # 已有两次记录说明这是第三次评分，即使仍需修改也要停止。
        if grade.result == 'needs_revision' and len(self.evaluations) == 2:
            # 先改成达到上限，再写入日志，调用者才看得出为何停止。
            evaluation['result'] = 'max_iterations_reached'
        # 保存这轮最终采用的判断。
        self.evaluations.append(evaluation)
        # 只有还能再改时才会重新请求主模型。
        if evaluation['result'] == 'needs_revision':
            # 把总体意见和每个缺口拼成一条修改要求。
            feedback = '\n'.join([grade.explanation, *grade.criteria])
            # 把反馈作为新消息追加，跳回模型，让它在原答案上修改。
            return {'messages': [HumanMessage(content=f'请按验收反馈修订：\n{feedback}')],
                    'jump_to': 'model'}
        # 通过、失败或达到上限都不再要求重写。
        return None


@router.post(
    "/rubric/run",
    summary="AI 漏答了一项，谁来发现并让它重写？",
    description=(
        "比如要求讲规划、文件和分工，第一版漏了文件，程序怎么让它补上？\n\n"
        "按顺序看 `evaluations` 里的 `result` 和 `criteria`。`needs_revision` 表示要求再改，`max_iterations_reached` 表示次数用完仍未通过。\n\n"
        "源码入口 `quality.py → RubricReview.after_agent`。"
    ),
)
# 学习怎么让 AI 发现自己漏答了问题，并把缺少的部分补上。
# 比如你要求举例，第一版只讲了概念。RubricReview.after_agent 会用同一个模型另开一次检查。
# 检查者指出缺少例子，程序把意见当作新消息送回去。最多检查 3 次，所以有答案也可能没通过。
def run_rubric(req: RubricRequest):
    # 两个角色使用同一模型配置，各自有独立的消息记录。
    model = get_deepseek_model()
    # 根据本次请求建立验收规则，计数从头开始。
    review = RubricReview(model, req.rubric)
    # 让架构导师每次打算结束时都经过验收。
    agent = build_learning_agent(model=model, middleware=[review], system_prompt='你是架构导师。')
    # 先回答用户问题，是否重写由中间件决定。
    result = agent.invoke({'messages': [('user', req.query)]})
    # 把最后答案与评分轨迹一起返回，方便核对是否改过。
    return {'reply': result['messages'][-1].text,
            'status': review.evaluations[-1]['result'],
            'evaluations': review.evaluations}


@router.post(
    "/profile/run",
    summary="同一个模型，怎么让它只看到指定的工具？",
    description=(
        "理解同一个 AI 在不同应用里为什么能做的事情不同。\n\n"
        "看 `profile` 里的 `excluded_tools` 和 `tool_description_overrides`。这里只返回配置和回复，要确认工具如何被过滤，去看 `visible` 的生成过程。\n\n"
        "源码入口 `harness.py → build_learning_agent`。"
    ),
)
# 学习如何让同一个模型在不同任务里看到不同的工具。
# 比如允许查知识卡，却不想让模型按文件名搜索。程序会从工具清单中去掉 glob，再改写知识卡的说明。
# 看 harness.py 中的 visible。删掉一个可选工具和在提示词里说“别用它”有什么区别？
def run_profile():
    # 拿到这次使用的对话模型。
    model = get_deepseek_model()
    # 约定回答的语言、角色和长短。
    prompt = '你是简洁的中文架构导师。'
    # 给知识卡工具补充主题示例，帮助模型正确填写参数。
    descriptions = {'lookup_architecture': '查询本地架构知识卡，主题包括 planning。'}
    # 装配时隐藏 glob，并只替换当前 Agent 看到的工具说明。
    agent = build_learning_agent(
        model=model, tools=[lookup_architecture], system_prompt=prompt,
        # 这里只隐藏 glob，查询知识卡的工具仍在，只是换了说明。
        excluded_tools={'glob'}, tool_descriptions=descriptions,
    )
    # 用规划问题测试它是否会选择知识卡。
    result = agent.invoke({'messages': [('user', '查询 planning 知识卡并用一句中文解释。')]})
    # 把装配参数一并展示，方便与实际回复对照。
    return {'reply': result['messages'][-1].text,
            'profile': {'base_system_prompt': prompt, 'excluded_tools': ['glob'],
                        'tool_description_overrides': descriptions}}


# 控制主动压缩实验是否用较小的演示门槛。
class CompactRequest(BaseModel):
    # 默认降低门槛，短对话也有机会触发压缩。
    teaching_threshold: bool = True


# 合成长度可控的历史，不用真的连续请求模型四次。
def _history(length: int):
    # 按对话先后顺序积累消息。
    messages = []
    # 准备四轮不同编号的问答，方便区分早期和近期内容。
    for index in range(4):
        # 每轮成对放入用户和助手的发言，用重复次数控制长度。
        messages.extend([
            ('user', f'资料 {index}：' + '规划跟踪状态，文件保存中间结果，委派隔离上下文。' * length),
            ('assistant', f'已记录资料 {index}。'),
        ])
    # 最后再提一个需要回忆旧内容的问题。
    messages.append(('user', '概括刚才讨论的主题。'))
    # 整段历史一次交给 Agent，前面四轮都是预置资料。
    return messages


# 两种实验共用执行流程，只改变历史长度、提示和触发条件。
def _run_history(*, manual, threshold):
    # 摘要和最终回答都要用到模型。
    model = get_deepseek_model()
    # 保留近期两条消息，让旧内容有机会被归档。
    compaction = HistoryCompaction(model, threshold, keep=('messages', 2), manual=manual)
    # 主动实验明确请求调用工具，自动实验只要求正常回答。
    prompt = '先调用 compact_conversation，再回答。' if manual else '用一句话回答。'
    # 把压缩检查放在每轮请求模型之前。
    agent = build_learning_agent(model=model, middleware=[compaction], system_prompt=prompt)
    # 自动实验用较长对话，主动实验缩短输入以减少提前自动压缩的机会。
    result = agent.invoke({'messages': _history(24 if not manual else 6)})
    # 保留完整记录，便于事后检查是否出现压缩工具调用。
    messages = result['messages']
    # 结合工具轨迹和归档文件判断压缩是否发生，不能只看回答。
    return {
        'reply': messages[-1].text,
        # 这里列出实际保存的原文路径，可以判断是否已完成归档。
        'history_files': sorted(path for path in result.get('files', {}) if path.startswith('/conversation_history/')),
        # 逐条展开模型请求。看到 compact_conversation 说明提出过请求，是否达到门槛还要看结果。
        'tool_calls': [call['name'] for msg in messages for call in getattr(msg, 'tool_calls', [])],
        # 这个数字统计完整历史，压缩后仍可能增加。
        'raw_message_count': len(messages),
    }


@router.post(
    "/summarization/run",
    summary="聊天太长时，程序怎么自动给模型腾出空间？",
    description=(
        "看看为什么模型少读了很多字，原来的聊天记录却还在。\n\n"
        "看 `history_files` 是否有归档。`raw_message_count` 统计原始消息，所以压缩后这个数也可能增加。\n\n"
        "源码入口 `compaction.py → before_model`。"
    ),
)
# 学习程序如何自动缩短下一次发给模型的对话，同时保留原文。
# 例如 9 条消息里只留最近 2 条，前 7 条就可以用一段摘要代替，原文另存到虚拟文件。
# 沿 compaction.py 的 before_model → _compact → wrap_model_call 看检查、归档和发送三个步骤。
def run_summarization():
    # 禁用主动工具，达到约 300 个输入 token 就尝试压缩。
    result = _run_history(manual=False, threshold=300)
    # 没有原文归档就缺少自动压缩成功的证据。
    if not result['history_files']:
        # 主动报错，避免接口成功却没有演示出目标行为。
        raise HTTPException(status_code=500, detail='预期摘要未触发：没有生成历史归档')
    # 把归档和回复交给 Swagger 对照。
    return result


@router.post(
    "/compact/run",
    summary="AI 能不能自己提出整理聊天记录？",
    description=(
        "试着让模型提前整理历史。它提出请求后，程序还会判断现在是否太早。\n\n"
        "`tool_calls` 说明模型提过什么要求，`history_files` 说明有没有归档。自动检查也会运行，不能只凭归档判断是谁触发的。\n\n"
        "源码入口 `compaction.py → compact_conversation`。"
    ),
)
# 学习模型主动要求压缩和程序自动压缩有什么区别。
# 这里多给模型一个工具。比如自动门槛是 300 个 token，模型读到 150 个就可以请求提前整理。
# 看 compaction.py 的 compact_conversation。即使模型开口了，没有合适的旧消息时程序也会拒绝。
def run_compact(req: CompactRequest):
    # 教学模式用 300，关闭后交给中间件按模型窗口选择门槛。
    return _run_history(manual=True, threshold=300 if req.teaching_threshold else None)
