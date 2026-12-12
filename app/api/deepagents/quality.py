"""Acceptance rubrics, model profiles, and observable context compaction."""

from functools import lru_cache

from deepagents import HarnessProfile, RubricMiddleware, create_deep_agent, register_harness_profile
from deepagents.backends import StateBackend
from deepagents.middleware.summarization import (
    SummarizationMiddleware,
    SummarizationToolMiddleware,
    create_summarization_tool_middleware,
)
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.api.langchain.deepseek import get_deepseek_model
from .demo import lookup_architecture

router = APIRouter(tags=["DeepAgents 学习 Demo"])


class RubricRequest(BaseModel):
    query: str = Field(default="用中文解释 DeepAgents 如何处理复杂任务。", min_length=1, max_length=1000)
    rubric: str = Field(
        default="结论必须分别说明规划、虚拟文件与子 Agent 的职责；必须指出一个设计取舍。",
        min_length=1, max_length=1000,
    )


class CompactRequest(BaseModel):
    teaching_threshold: bool = True


@router.post("/rubric/run", summary="按验收标准评分并自动修订")
def run_rubric(req: RubricRequest):
    evaluations = []
    agent = create_deep_agent(
        model=get_deepseek_model(),
        backend=StateBackend(),
        middleware=[RubricMiddleware(
            model=get_deepseek_model(), max_iterations=3,
            on_evaluation=lambda item: evaluations.append({
                "iteration": item["iteration"], "result": item["result"],
                "explanation": item["explanation"],
                "criteria": item["criteria"],
            }),
        )],
        system_prompt="你是架构导师。初稿简洁；若验收器指出缺口，按反馈补全再提交。",
    )
    result = agent.invoke({"messages": [{"role": "user", "content": req.query}], "rubric": req.rubric})
    status = evaluations[-1]["result"] if evaluations else "grader_not_run"
    return {
        "reply": str(result["messages"][-1].content),
        "status": status,
        "evaluations": evaluations,
    }


@lru_cache(maxsize=1)
def _profile_agent():
    model = get_deepseek_model()
    profile = HarnessProfile(
        base_system_prompt="你是简洁的中文架构导师。",
        excluded_tools=frozenset({"glob"}),
        tool_description_overrides={"lookup_architecture": "查询本地 DeepAgents 知识卡；不是实时联网资料。"},
    )
    # Profile registration is process-wide. This teaching profile also affects
    # later graphs built with the same DeepSeek model key in this process.
    register_harness_profile(f"deepseek:{model.model_name}", profile)
    return create_deep_agent(model=model, tools=[lookup_architecture])


@router.post("/profile/run", summary="按模型应用 HarnessProfile")
def run_profile():
    agent = _profile_agent()
    result = agent.invoke({"messages": [{"role": "user", "content": "查询 planning 知识卡并用一句中文解释。"}]})
    return {
        "reply": str(result["messages"][-1].content),
        "profile": {"base_system_prompt": "你是简洁的中文架构导师。",
                    "excluded_tools": ["glob"],
                    "tool_description_overrides": ["lookup_architecture"]},
    }


@router.post("/summarization/run", summary="强制触发 DeepAgents 历史压缩")
def run_summarization():
    model = get_deepseek_model()
    backend = StateBackend()
    agent = create_deep_agent(
        model=model, backend=backend,
        middleware=[SummarizationMiddleware(
            model=model, backend=backend, trigger=("tokens", 300), keep=("messages", 2),
        )],
        system_prompt="只回答用户当前问题，并尽量简短。",
    )
    messages = []
    for index in range(3):
        messages.extend([
            {"role": "user", "content": f"历史资料 {index}: " +
             "规划负责显式追踪任务状态；虚拟文件保存中间结果；子 Agent 隔离独立任务上下文。" * 8},
            {"role": "assistant", "content": f"已记录第 {index} 份历史资料。"},
        ])
    messages.append({"role": "user", "content": "用一句话概括刚才讨论的主题。"})
    result = agent.invoke({"messages": messages})
    history_paths = sorted(path for path in result.get("files", {}) if path.startswith("/conversation_history/"))
    if not history_paths:
        raise HTTPException(status_code=500, detail="预期摘要未触发：没有生成历史归档")
    return {"reply": str(result["messages"][-1].content),
            "history_files": history_paths,
            "raw_message_count": len(result["messages"])}


@router.post("/compact/run", summary="主动调用 compact_conversation")
def run_compact(req: CompactRequest):
    model = get_deepseek_model()
    backend = StateBackend()
    # The factory is the normal public API. Its eligibility gate follows the
    # model's context limit, so short teaching transcripts may be rejected.
    manual = create_summarization_tool_middleware(model, backend)
    if req.teaching_threshold:
        # Public constructors give this isolated lesson a reachable threshold.
        manual = SummarizationToolMiddleware(SummarizationMiddleware(
            model=model, backend=backend, trigger=("messages", 6), keep=("messages", 2),
        ))
    agent = create_deep_agent(
        model=model, backend=backend, middleware=[manual],
        system_prompt="先调用 compact_conversation 主动压缩历史，然后一句话回答。",
    )
    messages = []
    for index in range(4):
        messages.extend([
            {"role": "user", "content": f"资料 {index}：规划、文件和委派。"},
            {"role": "assistant", "content": f"已记录资料 {index}。"},
        ])
    messages.append({"role": "user", "content": "先主动压缩，再概括主题。"})
    result = agent.invoke({"messages": messages})
    calls = [call["name"] for message in result["messages"]
             for call in getattr(message, "tool_calls", [])]
    return {"reply": str(result["messages"][-1].content),
            "tool_calls": calls,
            "history_files": sorted(path for path in result.get("files", {})
                                    if path.startswith("/conversation_history/"))}
