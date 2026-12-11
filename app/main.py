from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import FastAPI

from app.api.database import router as database_router
from app.api.deepagents import router as deepagents_router
from app.api.deepseek_harness import router as deepseek_harness_router
from app.api.agnes import router as agnes_router
from app.api.langchain.lesson import react_router, router as lesson_router
from app.api.pi import router as pi_router
from app.api.routes import router as api_router
from app.db import dispose_database


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    try:
        yield
    finally:
        await dispose_database()


app = FastAPI(
    title="PyAgent API",
    description=(
        "PyAgent 后端 API，提供系统与数据库健康检查、DeepSeek 驱动的 ReAct Agent，"
        "以及 LangGraph、DeepAgents、Pi、Agnes 和 DeepSeek Harness 架构学习示例。"
        "交互式接口文档可在 /docs 查看。"
    ),
    version="0.1.0",
    openapi_tags=[
        {"name": "system", "description": "服务健康状态与基础入口。"},
        {"name": "database", "description": "RAG PostgreSQL 数据库连接检查。"},
        {
            "name": "ReAct Agent",
            "description": "由 DeepSeek 驱动的 ReAct Agent，可使用计算与时间工具。",
        },
        {
            "name": "LangGraph ReAct",
            "description": "使用 LangGraph 显式编排模型与工具节点的 ReAct 示例。",
        },
        {"name": "01-固定工作流", "description": "按固定顺序执行生成与摘要节点。"},
        {"name": "02-路由分发", "description": "识别意图并分发到对应处理节点。"},
        {"name": "02-常见路由方式", "description": "对比规则匹配、LLM 加 Python 分支和 LangGraph 条件边。"},
        {"name": "03-规划与执行", "description": "将目标拆解为步骤，逐步执行并汇总。"},
        {"name": "04-反思自检", "description": "生成内容后评审并按反馈迭代。"},
        {"name": "05-多智能体协作", "description": "由协调 Agent 将任务分派给专职子 Agent。"},
        {"name": "06-人机协同断点", "description": "演示人工审批中断与恢复流程。"},
        {"name": "07-用户主动暂停任务", "description": "用可点击页面演示步骤边界暂停、进度保存与恢复。"},
        {
            "name": "Pi Harness 学习 Demo",
            "description": "用 Python 教学复现 Pi 的 Agent Loop、Session Tree、Compaction、Skills 和 Extensions。",
        },
        {
            "name": "Agnes Harness 学习 Demo",
            "description": "用 Python 教学复现 Agnes 的 Host/Core/Loop 边界、Tool Runtime、审批和可恢复 Workflow。",
        },
        {
            "name": "DeepSeek Harness 学习 Demo",
            "description": "用 Python 教学复现 Cordis 插件装配、AgentLoop、Session Event Log 和 Tool Execution Pipeline。",
        },
    ],
    lifespan=lifespan,
)

app.include_router(api_router)
app.include_router(database_router)
app.include_router(deepagents_router)
app.include_router(lesson_router)
app.include_router(react_router)
app.include_router(pi_router)
app.include_router(agnes_router)
app.include_router(deepseek_harness_router)
