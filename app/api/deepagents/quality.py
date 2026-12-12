# 对比 Rubric、模型 Profile、被动摘要与主动压缩。
"""Acceptance rubrics, model profiles, and observable context compaction."""

# 从 `functools` 导入 `lru_cache`。
from functools import lru_cache

# 从 `deepagents` 导入 `HarnessProfile`、`RubricMiddleware`、`create_deep_agent`、`register_harness_profile`。
from deepagents import HarnessProfile, RubricMiddleware, create_deep_agent, register_harness_profile
# 从 `deepagents.backends` 导入 `StateBackend`。
from deepagents.backends import StateBackend
# 从 `deepagents.middleware.summarization` 导入 `SummarizationMiddleware`、`SummarizationToolMiddleware`、`create_summarization_tool_middleware`。
from deepagents.middleware.summarization import (
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    SummarizationMiddleware,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    SummarizationToolMiddleware,
    # 延续上面的表达式，将本行参数或数据一起交给当前操作。
    create_summarization_tool_middleware,
# 结束当前参数列表或数据容器，回到外层表达式。
)
# 从 `fastapi` 导入 `APIRouter`、`HTTPException`。
from fastapi import APIRouter, HTTPException
# 从 `pydantic` 导入 `BaseModel`、`Field`。
from pydantic import BaseModel, Field

# 从 `app.api.langchain.deepseek` 导入 `get_deepseek_model`。
from app.api.langchain.deepseek import get_deepseek_model
# 从 `.demo` 导入 `lookup_architecture`。
from .demo import lookup_architecture

# 将调用 `APIRouter`保存到 `router`。
router = APIRouter(tags=["DeepAgents 学习 Demo"])


# 声明 `RubricRequest`，为 FastAPI 校验数据并生成文档结构。
class RubricRequest(BaseModel):
    # 声明用户问题的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    query: str = Field(default="用中文解释 DeepAgents 如何处理复杂任务。", min_length=1, max_length=1000)
    # 声明`rubric`的类型，初始值由给请求或响应字段附加默认值、说明或校验给出。
    rubric: str = Field(
        # 传入缺省时使用的值：文本 `结论必须分别说明规划、虚拟文件与子 Agent 的职责；必须指出一个设计取舍。`。
        default="结论必须分别说明规划、虚拟文件与子 Agent 的职责；必须指出一个设计取舍。",
        # 传入最小长度：`1`。
        min_length=1, max_length=1000,
    # 结束当前参数列表或数据容器，回到外层表达式。
    )


# 声明 `CompactRequest`，为 FastAPI 校验数据并生成文档结构。
class CompactRequest(BaseModel):
    # 声明教学阈值开关的类型，初始值由`True`给出。
    teaching_threshold: bool = True


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/rubric/run", summary="按验收标准评分并自动修订")
# 定义函数 `run_rubric`，执行 Agent 并收集模型验收结果。
def run_rubric(req: RubricRequest):
    # 将构造列表保存到 `evaluations`。
    evaluations = []
    # 将把模型、工具与中间件装配为可执行的图保存到 `agent`。
    agent = create_deep_agent(
        # 传入模型：取得项目配置的 DeepSeek 模型对象。
        model=get_deepseek_model(),
        # 传入文件后端：使用图状态中的虚拟文件存储。
        backend=StateBackend(),
        # 传入`middleware`：构造列表。
        middleware=[RubricMiddleware(
            # 传入模型：取得项目配置的 DeepSeek 模型对象。
            model=get_deepseek_model(), max_iterations=3,
            # 传入`on_evaluation`：本行所列的表达式。
            on_evaluation=lambda item: evaluations.append({
                # 在当前字典中设置`iteration`：从当前元素取`iteration`。
                "iteration": item["iteration"], "result": item["result"],
                # 在当前字典中设置`explanation`：从当前元素取`explanation`。
                "explanation": item["explanation"],
                # 在当前字典中设置逐项验收标准：从当前元素取逐项验收标准。
                "criteria": item["criteria"],
            # 结束当前参数列表或数据容器，回到外层表达式。
            }),
        # 结束当前参数列表或数据容器，回到外层表达式。
        )],
        # 传入系统提示词：文本 `你是架构导师。初稿简洁；若验收器指出缺口，按反馈补全再提交。`。
        system_prompt="你是架构导师。初稿简洁；若验收器指出缺口，按反馈补全再提交。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 将同步运行已装配的图或工具保存到 `result`。
    result = agent.invoke({"messages": [{"role": "user", "content": req.query}], "rubric": req.rubric})
    # 将`evaluations[-1]['result'] if evaluations else 'grader_not_run'`保存到 `status`。
    status = evaluations[-1]["result"] if evaluations else "grader_not_run"
    # 向调用方返回按下列键值组装字典。
    return {
        # 在当前字典中设置最终回答：转换为字符串。
        "reply": str(result["messages"][-1].content),
        # 在当前字典中设置执行状态：执行状态。
        "status": status,
        # 在当前字典中设置Rubric 各轮评分：Rubric 各轮评分。
        "evaluations": evaluations,
    # 结束当前参数列表或数据容器，回到外层表达式。
    }


# 缓存装配后的对象，后续请求可以复用此实例。
@lru_cache(maxsize=1)
# 为当前 DeepSeek 模型注册教学 Profile，再构建会读到该配置的 Agent。
def _profile_agent():
    # 将取得项目配置的 DeepSeek 模型对象保存到 `model`。
    model = get_deepseek_model()
    # 将调用 `HarnessProfile`保存到 `profile`。
    profile = HarnessProfile(
        # 传入`base_system_prompt`：文本 `你是简洁的中文架构导师。`。
        base_system_prompt="你是简洁的中文架构导师。",
        # 传入从模型可见列表排除的工具：调用 `frozenset`。
        excluded_tools=frozenset({"glob"}),
        # 传入工具描述覆盖配置：按下列键值组装字典。
        tool_description_overrides={"lookup_architecture": "查询本地 DeepAgents 知识卡；不是实时联网资料。"},
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # Profile registration is process-wide. This teaching profile also affects
    # later graphs built with the same DeepSeek model key in this process.
    # 调用 `register_harness_profile`。
    register_harness_profile(f"deepseek:{model.model_name}", profile)
    # 向调用方返回把模型、工具与中间件装配为可执行的图。
    return create_deep_agent(model=model, tools=[lookup_architecture])


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/profile/run", summary="按模型应用 HarnessProfile")
# 定义函数 `run_profile`。
def run_profile():
    # 将调用 `_profile_agent`保存到 `agent`。
    agent = _profile_agent()
    # 将同步运行已装配的图或工具保存到 `result`。
    result = agent.invoke({"messages": [{"role": "user", "content": "查询 planning 知识卡并用一句中文解释。"}]})
    # 向调用方返回按下列键值组装字典。
    return {
        # 在当前字典中设置最终回答：转换为字符串。
        "reply": str(result["messages"][-1].content),
        # 在当前字典中设置`profile`：按下列键值组装字典。
        "profile": {"base_system_prompt": "你是简洁的中文架构导师。",
                    # 在当前字典中设置从模型可见列表排除的工具：构造列表。
                    "excluded_tools": ["glob"],
                    # 在当前字典中设置工具描述覆盖配置：构造列表。
                    "tool_description_overrides": ["lookup_architecture"]},
    # 结束当前参数列表或数据容器，回到外层表达式。
    }


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/summarization/run", summary="强制触发 DeepAgents 历史压缩")
# 定义函数 `run_summarization`，用内置长历史与教学阈值展示被动压缩。
def run_summarization():
    # 将取得项目配置的 DeepSeek 模型对象保存到 `model`。
    model = get_deepseek_model()
    # 将使用图状态中的虚拟文件存储保存到 `backend`。
    backend = StateBackend()
    # 将把模型、工具与中间件装配为可执行的图保存到 `agent`。
    agent = create_deep_agent(
        # 传入模型：模型。
        model=model, backend=backend,
        # 传入`middleware`：构造列表。
        middleware=[SummarizationMiddleware(
            # 传入模型：模型。
            model=model, backend=backend, trigger=("tokens", 300), keep=("messages", 2),
        # 结束当前参数列表或数据容器，回到外层表达式。
        )],
        # 传入系统提示词：文本 `只回答用户当前问题，并尽量简短。`。
        system_prompt="只回答用户当前问题，并尽量简短。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 将构造列表保存到 `messages`。
    messages = []
    # 遍历 `range(3)`，当前元素赋给 `index`。
    for index in range(3):
        # 调用 `extend`。
        messages.extend([
            # 在当前字典中设置消息角色：文本 `user`。
            {"role": "user", "content": f"历史资料 {index}: " +
             # `'规划负责显式追踪任务状态；虚拟文件保存中间结果；子 Agent 隔离独立任务上下文。' * 8`。
             "规划负责显式追踪任务状态；虚拟文件保存中间结果；子 Agent 隔离独立任务上下文。" * 8},
            # 在当前字典中设置消息角色：文本 `assistant`。
            {"role": "assistant", "content": f"已记录第 {index} 份历史资料。"},
        # 结束当前参数列表或数据容器，回到外层表达式。
        ])
    # 把元素追加到列表或事件日志。
    messages.append({"role": "user", "content": "用一句话概括刚才讨论的主题。"})
    # 将同步运行已装配的图或工具保存到 `result`。
    result = agent.invoke({"messages": messages})
    # 将返回排序后的新列表保存到 `history_paths`。
    history_paths = sorted(path for path in result.get("files", {}) if path.startswith("/conversation_history/"))
    # 只有满足 `not history_paths` 才进入此分支。
    if not history_paths:
        # 向 HTTP 客户端返回指定状态码与错误信息。
        raise HTTPException(status_code=500, detail="预期摘要未触发：没有生成历史归档")
    # 向调用方返回按下列键值组装字典。
    return {"reply": str(result["messages"][-1].content),
            # 在当前字典中设置`history_files`：`history_paths`。
            "history_files": history_paths,
            # 在当前字典中设置原始消息数量：计算元素或字符数量。
            "raw_message_count": len(result["messages"])}


# 将下方处理函数登记到 FastAPI 路由。
@router.post("/compact/run", summary="主动调用 compact_conversation")
# 定义函数 `run_compact`，给模型提供主动压缩工具并返回调用与归档轨迹。
def run_compact(req: CompactRequest):
    # 将取得项目配置的 DeepSeek 模型对象保存到 `model`。
    model = get_deepseek_model()
    # 将使用图状态中的虚拟文件存储保存到 `backend`。
    backend = StateBackend()
    # The factory is the normal public API. Its eligibility gate follows the
    # model's context limit, so short teaching transcripts may be rejected.
    # 将用模型默认门槛装配主动压缩工具保存到 `manual`。
    manual = create_summarization_tool_middleware(model, backend)
    # 教学请求改用较低的门槛，让内置短历史具备主动压缩资格。
    if req.teaching_threshold:
        # Public constructors give this isolated lesson a reachable threshold.
        # 将向模型暴露主动压缩工具保存到 `manual`。
        manual = SummarizationToolMiddleware(SummarizationMiddleware(
            # 传入模型：模型。
            model=model, backend=backend, trigger=("messages", 6), keep=("messages", 2),
        # 结束当前参数列表或数据容器，回到外层表达式。
        ))
    # 将把模型、工具与中间件装配为可执行的图保存到 `agent`。
    agent = create_deep_agent(
        # 传入模型：模型。
        model=model, backend=backend, middleware=[manual],
        # 传入系统提示词：本行定义的文本。
        system_prompt="先调用 compact_conversation 主动压缩历史，然后一句话回答。",
    # 结束当前参数列表或数据容器，回到外层表达式。
    )
    # 将构造列表保存到 `messages`。
    messages = []
    # 遍历 `range(4)`，当前元素赋给 `index`。
    for index in range(4):
        # 调用 `extend`。
        messages.extend([
            # 在当前字典中设置消息角色：文本 `user`。
            {"role": "user", "content": f"资料 {index}：规划、文件和委派。"},
            # 在当前字典中设置消息角色：文本 `assistant`。
            {"role": "assistant", "content": f"已记录资料 {index}。"},
        # 结束当前参数列表或数据容器，回到外层表达式。
        ])
    # 把元素追加到列表或事件日志。
    messages.append({"role": "user", "content": "先主动压缩，再概括主题。"})
    # 将同步运行已装配的图或工具保存到 `result`。
    result = agent.invoke({"messages": messages})
    # 将遍历来源并按表达式提取所需数据保存到 `calls`。
    calls = [call["name"] for message in result["messages"]
             # 为前面的推导表达式逐项提供输入。
             for call in getattr(message, "tool_calls", [])]
    # 向调用方返回按下列键值组装字典。
    return {"reply": str(result["messages"][-1].content),
            # 在当前字典中设置工具工具调用列表：工具调用列表。
            "tool_calls": calls,
            # 在当前字典中设置`history_files`：返回排序后的新列表。
            "history_files": sorted(path for path in result.get("files", {})
                                    # 仅保留符合此条件的元素。
                                    if path.startswith("/conversation_history/"))}
