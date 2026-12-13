# 先读四个请求函数，最后再看模型和会话是怎样准备的。
"""先问一个问题，记下 session_id。再带着这个编号追问，观察模型怎么接上上文。"""
from __future__ import annotations  # 类型说明可以稍后再解析，读流程时可以先跳过。

from typing import Any  # 工具返回的资料格式各不相同，所以部分字段允许多种值。

from fastapi import APIRouter, HTTPException  # 路由负责接收请求，HTTPException 负责把失败原因告诉调用方。
from pydantic import BaseModel, Field  # 这些规则会同时用来检查输入和生成 Swagger 表单。

from app.api.langchain.deepseek import get_deepseek_model  # 提问和写摘要都用项目配置好的 DeepSeek。
# 一个扩展负责记下工具使用情况，注册表负责在合适的时候通知它。
from .extensions import DemoAuditExtension, ExtensionRunner
from .resources import buildSystemPrompt  # 给模型准备工作要求和可供查阅的技能目录。
from .runtime import Agent  # 模型提出工具请求以后，由运行器安排执行和下一轮提问。
from .session import SessionManager  # 追问、切换分支和写摘要都要找回同一份历史。
from .tools import createCodingTools  # 读笔记、写笔记、查知识卡的实际功能来自这里。

# Swagger 里这四个请求共用 /api/v1/pi 这个开头。
router = APIRouter(prefix="/api/v1/pi", tags=["Pi Harness 学习 Demo"])


# 比如让 AI 写一份笔记再读回来。一次提问里，模型可能要先后决定查什么、写什么、怎么回答。
class PiRunRequest(BaseModel):
    # 在 Swagger 里直接传 {}，就会按下面这个例子查资料、写笔记、再读回来。
    query: str = Field(
        default=(  # 这个例子让你同时看到读资料和保存结果的过程。
            # 先查写笔记需要的资料，减少模型凭印象回答的机会。
            "先读取 skills/pi-core/SKILL.md，再查询 agent-loop 和 session-tree 知识卡。"
            # 再读回笔记，核对文件里的内容和模型声称写下的内容是否一致。
            "把 Pi 的核心请求链路总结到 workspace/pi-summary.md，最后读回文件并总结。"
        ),
        min_length=1,  # 至少写一个字符，避免把空问题交给模型。
        max_length=3000,  # 本练习把单次提问限制在 3000 个字符以内。
    )
    # 第一次提问可以留空。追问时把上次返回的 session_id 填回来，程序才知道接着哪段聊。
    session_id: str | None = None
    # 一次提问可以问模型好几次。比如先请它选工具，再把查到的内容拿给它看，这就用了两轮。
    max_turns: int = Field(default=6, ge=1, le=12)


# 想从哪一句接着聊，就在 all_entries 里找到那句话，填它的 id。
class PiBranchRequest(BaseModel):
    # 例如想从上次的回答继续，填那条回答的 id，别填整段会话的 session_id。
    entry_id: str = Field(min_length=1, max_length=80)


# reply 是你看到的答案。想知道它是怎么来的，先看 tool_calls，再翻 session 里的原话。
class PiRunResponse(BaseModel):
    session_id: str  # 把这个编号带到另外三个接口，就能找到同一段对话。
    reply: str  # 先看这句话，判断模型答完了还是已经用完轮数。
    # 想看先后顺序就看 events。比如先出现读文件的记录，随后又开始了新一轮问答。
    events: list[dict[str, Any]]
    tool_calls: list[dict[str, Any]]  # 查某次操作时，能看到它用的参数、是否失败以及结果预览。
    # 扩展也在旁边记了一份。可以对照 tool_calls，看看哪些操作被它拦住了。
    extension_audit: dict[str, Any]
    session: dict[str, Any]  # 这里也能看到以前的问答，方便检查新问题接在了哪一句后面。


# 学习 Agent Loop，也就是“问模型、替它做事、把结果交回去”的循环。
# 1. 问一次，为什么模型可能要回答两轮？
# 比如你问“笔记写了什么”，模型先请程序读文件，拿到原文后才能回答。
@router.post("/run", summary="1. 提问，看看模型用了哪些工具", response_model=PiRunResponse)
# 在 events 里找两次 turn_start，看看中间有没有一次工具调用。
async def prompt(req: PiRunRequest) -> PiRunResponse:
    # 假如你只问“再举个例子”，程序得先找回上次的对话，才知道要举什么例子。
    session = openSession(req.session_id)
    # 每次提问都重新记一份工具使用记录，这样上次读过的文件不会算到这次头上。
    audit = DemoAuditExtension()
    # 把对话、工具和模型交给同一个助手。准备好这些以后，才开始处理问题。
    agent = createAgent(session, audit, req.max_turns)

    # 想知道工具结果怎么回到模型，读 runtime.py 的 runLoop 就够了。
    try:
        result = await agent.prompt(req.query)  # 这里等的是整次提问结束。中间可能已经查了几份资料。
    except Exception as exc:  # 如果整次任务没能完成，调用方需要知道卡在哪里。
        # 把失败原因交给 Swagger，避免用户把半成品当成最终答案。
        raise HTTPException(502, f"Pi Demo 执行失败：{type(exc).__name__}: {exc}") from exc

    # 把答案和过程一起交给 Swagger。下次追问只要带回会话编号，不用把整段历史再发一遍。
    return PiRunResponse(
        session_id=session.session_id,  # 下一次沿用这个编号，就能接着本次回答往下聊。
        # 对照扩展看到的事件和工具，检查它在哪些步骤参与了工作。
        extension_audit={"events_seen": audit.events, "tool_calls": audit.tool_calls},
        # agent.prompt 已经准备好 reply、events、tool_calls 和 session，放在这里一起返回。
        **result,
    )


# 学习上下文选择。程序要从保存的所有对话里，挑出下一轮模型需要读的那部分。
# 2. 保存过的话，模型下次都会看到吗？
# 对照所有分支、当前分支和下次要发给模型的历史，看看它们差在哪儿。
@router.get("/sessions/{session_id}", summary="2. 查看对话，看看下次提问时模型能读到哪些记录")
# 看 next_context_ids，再去 all_entries 中找出这些编号对应的原话。
def getSession(session_id: str) -> dict:
    session = requireSession(session_id)  # 这里只读已有会话，查历史不需要请求模型。
    # 先沿当前分支找出聊过的话。如果压缩过，再把较早的对话换成摘要。
    history = session.buildContextEntries()
    return {  # 一份历史给模型用，另一份完整记录留给人查看。
        # 按这里的顺序去 all_entries 找原文，就能还原下一轮会读到的历史。
        "next_context_ids": [entry["id"] for entry in history],
        # 这里把完整记录也带回来，方便你对照哪些话还存在，但下次不会发给模型。
        **session.describe(),
    }


# 学习对话压缩。旧内容改用摘要，最近一轮仍然保留原话。
# 3. 假如先问了“什么是工具”，又问了“怎么调用”，只把第一轮写成摘要。
# 保留第二轮的完整问答，下一次说“再举个例子”时，模型才知道你指什么。
@router.post("/sessions/{session_id}/compact", summary="3. 把旧对话写成摘要，保留最后一轮原话")
# 调完再查会话，看 next_context_ids 的第一项是不是新摘要的编号。
async def compact(session_id: str) -> dict:
    session = requireSession(session_id)  # 只压缩你选中的这段会话，不会整理其他会话。
    # 从最后一次提问前面切开。左边交给模型写摘要，右边的问答保持原样。
    old_messages, last_question = session.prepareCompaction()
    # 只提过一个问题时，即使中间调了好几个工具，也没有更早的一轮可以压缩。
    if not old_messages:
        raise HTTPException(409, "至少需要两轮用户消息，才能压缩较早的历史")  # 等同一段对话里有了第二个问题，才有可以压缩的旧内容。

    # 给每句话标明是谁说的，免得模型把用户的猜测当成工具查到的事实。
    transcript = session.formatEntries(old_messages)
    summary = await generateSummary(transcript)  # 只把旧部分交给模型，最近那轮的细节不会被改写。
    # 把摘要作为一条新记录追加到末尾。以后切回压缩前的位置，仍能读到当时的原话。
    entry = session.appendCompaction(
        summary=summary,  # 这段短文以后会代替前面几轮的原文。
        # 记住从哪句开始读原文。下次提问时，buildContextEntries 会按这个编号找回来。
        first_kept_entry_id=last_question["id"],
        tokens_before=max(1, len(transcript) // 4),  # 粗估旧对话长度，不能用来核对账单。
    )
    # 两个编号各有用途。一个指向保留的那句提问，另一个指向刚写好的摘要。
    return {
        "summary": summary,  # 先读一读摘要，检查重要要求有没有漏掉。
        "first_kept_entry_id": last_question["id"],  # 用这个编号找到仍然保留原话的第一个问题。
        "compaction_entry_id": entry["id"],  # 用这个编号找到模型新写的摘要。
        "session": session.describe(),  # 比较压缩前后的记录数，可以发现旧记录没有被删掉。
    }


# 学习会话树。同一个回答后面可以接不同的问题，两种聊法都能保留。
# 4. 已经聊了 A → B → C，想回到 B 换个问题，怎么办？
# 这里只选中 B。下次带着原 session_id 问 D，才会形成 A → B → D。原来的 C 仍在。
@router.post("/sessions/{session_id}/branch", summary="4. 选一句旧回答，从那里重新聊")
# 先看 leaf_id 是否改变，再追问一次，检查新消息的 parentId 指向谁。
def branch(session_id: str, req: PiBranchRequest) -> dict:
    # session_id 选中整段对话，下面的 entry_id 再选出其中一句。
    session = requireSession(session_id)
    try:  # 切换前先确认这条消息确实属于当前会话。
        # 把 B 记为当前聊到的位置。等下次提问时，新消息的 parentId 就会指向 B。
        session.branch(req.entry_id)
    except ValueError as exc:  # 可能选错了消息编号，也可能它属于另一段对话。
        raise HTTPException(404, str(exc)) from exc  # 找不到这句话就留在原处，让用户重新选择。
    # 这时可以检查 leaf_id 是否变成了 B。还没有人说新话，所以记录总数不变。
    return session.describe()


# 下面是打开文件、连接模型等准备工作，第一遍读到这里就可以停了。

# 第一次提问时创建会话。带着旧编号回来时，读出之前的消息和上次选中的位置。
# 提问时可以从头开始，也可以接着之前的话题聊。
def openSession(session_id: str | None) -> SessionManager:
    try:  # 会话编号还要用作文件名，打开前会先检查它。
        return SessionManager(session_id)  # 从已有文件找回历史，第一次提问则准备一份空记录。
    except ValueError as exc:  # 编号里有不适合作为文件名的字符时，在这里说明。
        raise HTTPException(400, str(exc)) from exc  # 把具体的格式要求交给提问者，方便改正。


# 只有提问可以新建会话。查历史时输错编号，应当提示找不到。
def requireSession(session_id: str) -> SessionManager:
    if not SessionManager.exists(session_id):  # 查历史前先确认文件在不在，免得输错编号反而建了空会话。
        raise HTTPException(404, "Session 不存在")  # 找不到时请先核对上一次返回的 session_id。
    return openSession(session_id)  # 沿用提问时的读取方式，找回当时选中的分支。


# 告诉模型有哪些工具可用，并让扩展记录本次提问中实际发生的操作。
def createAgent(session, audit, max_turns):
    try:  # 如果模型没配置好，趁还没开始处理问题就告诉用户。
        # 这里先准备模型。真正把问题发出去，要等 runLoop 开始处理这一轮。
        model = get_deepseek_model()
    except ValueError as exc:  # 配置值不符合模型要求时，保留原来的说明。
        raise HTTPException(400, str(exc)) from exc  # 让调用方看到具体是哪个值需要调整。
    except RuntimeError as exc:  # 例如没有配置模型密钥，就无法发起提问。
        raise HTTPException(503, str(exc)) from exc  # 告诉调用方模型暂时用不了，换个问题也解决不了。
    return Agent(  # 把下面这些准备工作集中到一起，提问接口只管交代任务。
        model=model,  # 模型决定下一步该回答还是请求工具。
        session=session,  # 同一个会话既提供旧消息，也接收新答案。
        # 例如模型提出“读笔记”，程序就从这份清单里找到真正读文件的函数。
        tools=createCodingTools(),
        # 先让模型看技能目录。它选中某个技能以后，才需要读那份技能的详细说明。
        system_prompt=buildSystemPrompt(),
        # 把前面那份记录交给扩展。它还会在写文件前检查目标位置。
        extensions=ExtensionRunner([audit]),
        max_turns=max_turns,  # 这次最多问模型几轮，由提问者在 Swagger 里指定。
    )


# 摘要只需要读旧对话，不需要给模型读写文件的工具。
async def generateSummary(transcript: str) -> str:
    try:  # 摘要生成失败时，调用方不能把失败提示存成摘要。
        model = get_deepseek_model()  # 这里和普通提问使用同一套模型配置。
        response = await model.ainvoke([  # 只问模型一次，直接取回它写好的摘要。
            ("system", "你负责压缩 Agent 对话历史。保留目标、约束、关键事实、已完成工作、"  # 先交代以后继续聊天还会用到哪些信息。
                       "关键决策和下一步。不要编造，不要遗漏仍影响后续工作的约束。"),  # 尤其要留下已经定好的事情，免得下次又从头讨论。
            # 这里只发送前 24000 个字符。旧对话太长时，后面的内容可能没有写进摘要。
            ("user", transcript[:24000]),
        ])
        return response.text  # 保存时只需要摘要正文，其他模型信息不用带到下一轮。
    except RuntimeError as exc:  # 例如模型服务还没配置好，暂时无法压缩。
        raise HTTPException(503, str(exc)) from exc  # 先解决服务问题，再用原会话重试。
    except Exception as exc:  # 请求中断等其他错误也要告诉用户。
        # 带上失败原因，方便查明为什么没出现新摘要。
        raise HTTPException(502, f"生成摘要失败：{type(exc).__name__}: {exc}") from exc
