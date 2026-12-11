import ast  # 解析数学表达式为语法树，用于安全求值
from functools import wraps  # 保留被包装工具函数的元信息与签名
import inspect  # 读取工具函数签名以绑定参数名
import operator  # 提供加、减、乘、除等运算函数
import time  # 统计工具执行耗时
from datetime import datetime  # 获取当前时间给 current_time 工具用
from typing import Literal  # 限制 confidence 字段只能取三个固定值

import httpx  # 拦截每一轮 LLM HTTP 请求与响应并记录日志
from fastapi import APIRouter, HTTPException  # 定义路由和抛出 HTTP 错误
from langchain.agents import create_agent  # LangChain 1.x 官方 agent 构建函数
from langchain.tools import tool  # 把普通函数包装成 agent 可调用的工具
from pydantic import BaseModel, Field  # 定义结构化输出模型和字段描述

from app.debug import log
from app.api.langchain.deepseek import get_deepseek_model

router = APIRouter(prefix="/api/v1/langchain", tags=["ReAct Agent"])


# ========== 1. 结构化输出：agent 最终返回的内容模型 ==========

class Answer(BaseModel):  # 用 Pydantic 模型约束 agent 的最终输出格式
    """ReAct Agent 的结构化响应。"""

    question: str = Field(description="用户提交的问题")
    answer: str = Field(description="ReAct Agent 生成的回答")
    key_points: list[str] = Field(description="回答中的关键要点")
    tools_used: list[str] = Field(default_factory=list, description="本次回答调用的工具名称")
    confidence: Literal["high", "medium", "low"] = Field(description="回答置信度：高、中或低")


# ========== 2. tools：给 agent 用的简单工具 ==========


def _log_tool_call(func):
    """记录工具每次调用的入参、结果、异常与耗时。"""
    signature = inspect.signature(func)

    @wraps(func)
    def wrapper(*args, **kwargs):
        bound = signature.bind(*args, **kwargs)
        bound.apply_defaults()
        log({"tool": func.__name__, "args": dict(bound.arguments)})
        start = time.perf_counter()
        try:
            result = func(*args, **kwargs)
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
            log({
                "tool": func.__name__,
                "error": f"{type(exc).__name__}: {exc}",
                "elapsed_ms": elapsed_ms,
            })
            raise
        elapsed_ms = round((time.perf_counter() - start) * 1000, 2)
        log({"tool": func.__name__, "result": result, "elapsed_ms": elapsed_ms})
        return result

    return wrapper


@tool  # 装饰器：把普通函数变成 agent 能调用的工具，docstring 是工具说明
@_log_tool_call
def calculator(expression: str) -> float:  # 参数 expression 是待计算的数学表达式字符串
    """计算一个数学表达式并返回结果，例如 2 + 3 * 4。"""  # agent 靠这句话判断何时调用此工具
    # 白名单运算符，防止 eval 执行任意代码  # 只允许四则运算，拒绝其他任何语法
    ops = {  # 语法树节点类型 -> 对应运算函数
        ast.Add: operator.add,  # 加号 -> 加法
        ast.Sub: operator.sub,  # 减号 -> 减法
        ast.Mult: operator.mul,  # 乘号 -> 乘法
        ast.Div: operator.truediv,  # 除号 -> 除法
    }

    def calc(node):  # 递归函数：求值语法树的一个节点
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):  # 节点是数字字面量
            return node.value  # 直接返回这个数字
        if isinstance(node, ast.BinOp) and type(node.op) in ops:  # 节点是二元运算，且运算符在白名单里
            return ops[type(node.op)](calc(node.left), calc(node.right))  # 先算左右两边，再套用运算函数
        raise ValueError("仅支持 + - * / 运算")  # 出现其他语法（如变量、函数调用）直接报错

    return calc(ast.parse(expression, mode="eval").body)  # 把字符串解析成语法树，从根节点开始求值


@tool  # 装饰器：包装成工具
@_log_tool_call
def current_time() -> str:  # 无参数，返回当前时间字符串
    """获取当前的日期和时间。"""  # agent 靠这句话判断何时调用此工具
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")  # 格式化输出如 2026-12-05 10:30:00


# ========== 3. skills：每个 skill 就是一段写入 system prompt 的指令 ==========

SKILLS = {  # skill 注册表：skill 名 -> 该技能的行为规则
    "math": "遇到数学计算必须调用 calculator 工具，不要口算。",  # 数学类 skill 的规则
    "time": "遇到时间日期问题必须调用 current_time 工具，不要凭记忆回答。",  # 时间类 skill 的规则
    "general": "直接回答问题，保持简洁，按要点组织内容。",  # 通用问答 skill 的规则
}


def build_system_prompt() -> str:  # 把所有 skill 指令拼成 system prompt
    skill_lines = "\n".join(f"- {name}：{rule}" for name, rule in SKILLS.items())  # 每个 skill 一行，格式如 "- math：……"
    return (  # 返回完整的 system prompt 字符串
        "你是问答助手，可用工具：calculator（计算）、current_time（当前时间）。\n"  # 第一部分：告知可用工具
        f"按问题类型遵守对应 skill 指引：\n{skill_lines}"  # 第二部分：所有 skill 指令，由模型按问题类型选用
    )


# ========== 4. agent：模型 + 工具 + skill 指令 + 结构化输出 ==========

_agent = None  # agent 单例缓存，避免每次请求都重新构建


def _log_llm_request(request: httpx.Request) -> None:
    """记录 LLM 请求大小，不记录可能含敏感内容的 URL 或请求体。"""
    request.read()
    log({
        "llm_request_method": request.method,
        "llm_request_bytes": len(request.content),
    })


def _log_llm_response(response: httpx.Response) -> None:
    """记录 LLM 响应状态和大小，不记录可能含敏感内容的响应体。"""
    response.read()
    log({
        "llm_response_status": response.status_code,
        "llm_response_bytes": len(response.content),
    })


def _create_llm_http_client() -> httpx.Client:
    """构造带请求/响应日志钩子的同步 HTTP 客户端。"""
    return httpx.Client(
        event_hooks={
            "request": [_log_llm_request],
            "response": [_log_llm_response],
        }
    )


def get_agent():  # 懒加载 agent 的函数
    global _agent  # 声明修改模块级缓存变量
    if _agent is None:  # 只有第一次调用时才创建
        model = get_deepseek_model(http_client=_create_llm_http_client())
        _agent = create_agent(  # 构建一个带工具和结构化输出的 agent
            model,  # 使用的 LLM
            tools=[calculator, current_time],  # 注册的两个工具
            system_prompt=build_system_prompt(),  # 注入 skill 指令的系统提示词
            response_format=Answer,  # 最终输出转成 Answer 模型
        )
    return _agent  # 返回缓存的 agent 实例


# ========== 5. 路由 ==========

class AskRequest(BaseModel):
    """运行 ReAct Agent 所需的用户输入。"""

    question: str = Field(min_length=1, description="要交给 ReAct Agent 处理的问题，不能为空")


@router.post(
    "/ask",
    summary="运行 ReAct Agent",
    description=(
        "使用 DeepSeek 驱动 ReAct Agent。Agent 会根据问题决定是否调用 "
        "`calculator` 数学计算工具或 `current_time` 当前时间工具，并返回结构化回答。"
    ),
    response_description="包含原问题、回答、关键要点、工具调用记录和置信度的结构化结果。",
)
def ask(req: AskRequest) -> Answer:  # 同步函数，FastAPI 会自动放到线程池执行
    try:  # 捕获 agent 构建阶段的配置错误
        result = get_agent().invoke(  # 运行 agent，完整流程：思考 -> 可能调用工具 -> 生成结构化结果
            {"messages": [{"role": "user", "content": req.question}]}  # 把用户问题作为一条用户消息传入
        )
    except RuntimeError as exc:  # 缺少 API key 等配置问题
        raise HTTPException(status_code=503, detail=str(exc)) from exc  # 转成服务未配置响应
    return result["structured_response"]  # 结构化结果放在 structured_response 字段，直接作为 JSON 返回
