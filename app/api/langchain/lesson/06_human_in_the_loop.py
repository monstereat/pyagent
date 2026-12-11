"""演示可恢复的人工审批流程；SQL 仅模拟执行。"""  # 说明模块用途和执行边界

import sqlite3  # 用 SQLite 保存 LangGraph 检查点
from functools import lru_cache  # 缓存图和数据库连接，供多次请求复用
from pathlib import Path  # 组合项目内的检查点文件路径
from typing import Literal, TypedDict  # 限定审批值并声明图状态结构
from uuid import uuid4  # 未指定任务 ID 时生成独立 ID

from fastapi import APIRouter, Body, HTTPException  # 定义接口、请求示例和错误响应
from langgraph.checkpoint.sqlite import SqliteSaver  # 将中断现场持久化到 SQLite
from langgraph.graph import END, START, StateGraph  # 构建审批状态图
from langgraph.types import Command, interrupt  # 暂停流程并根据人工决定恢复
from pydantic import BaseModel, ConfigDict, Field  # 定义请求、响应及 Swagger 示例
from app.debug import log  # 输出调试日志，不中断执行

# 创建当前模块的 FastAPI 路由实例
router = APIRouter(prefix="/lesson/hitl", tags=["06-人机协同断点"])  # 汇总本示例的两个路由
DATA = Path(__file__).resolve().parents[4] / ".tmp" / "lesson-hitl"  # 检查点保存在项目临时目录
EXAMPLE_SQL = "DELETE FROM demo_users WHERE id = 123;"  # Swagger 使用的模拟 SQL
EXAMPLE_THREAD_ID = "demo-approval-001"  # Swagger 两个接口共用的示例任务 ID

# 1. 定义图状态
class ApprovalState(TypedDict):  # 定义节点之间共享的数据字段
    sql_command: str  # 等待审批的 SQL 文本
    decision: Literal["approve", "reject"]  # 人工批准或拒绝的结果
    status: str  # 最终操作状态说明

# 2. 审批节点只负责暂停；恢复后再进入执行或拒绝节点
def request_approval(state: ApprovalState) -> dict:  # 暂停图并等待人工审批
    decision = interrupt({  # 把待审批内容返回调用方；恢复时这里接收人工决定
        "warning": "请核对 SQL 内容，确认是否批准这项模拟操作。",  # 告知审批人要核对内容
        "sql": state["sql_command"],  # 展示本次申请对应的 SQL
        "simulation": True,  # 明确本示例不会操作真实数据库
    })  # 暂停时保存现场；恢复时节点重跑，interrupt 返回人工决定
    if decision not in ("approve", "reject"):  # 防止绕过接口直接传入其他决定
        raise ValueError("审批决定必须是 approve 或 reject")  # 拒绝不支持的审批值
    return {"decision": decision}  # 把决定写回图状态供条件边使用


def route_decision(state: ApprovalState) -> str:  # 根据审批结果选择下一节点
    return "execute_sql" if state["decision"] == "approve" else "reject_sql"  # 批准才进入执行分支


def execute_sql(state: ApprovalState) -> dict:  # 演示获批后的操作位置
    return {"status": f"已批准，模拟执行以下 SQL（未连接数据库）：{state['sql_command']}"}  # 仅返回模拟结果


def reject_sql(state: ApprovalState) -> dict:  # 处理人工拒绝的分支
    return {"status": "已拒绝：未执行 SQL。"}  # 明确记录未执行操作

# 3. 构建并编译图（必须传入 checkpointer 才能保存断点现场）
builder = StateGraph(ApprovalState)  # 用 ApprovalState 创建状态图
builder.add_node("request_approval", request_approval)  # 注册等待人工审批节点
builder.add_node("execute_sql", execute_sql)  # 注册获批后的模拟执行节点
builder.add_node("reject_sql", reject_sql)  # 注册拒绝后的终止节点
builder.add_edge(START, "request_approval")  # 图从审批节点开始
builder.add_conditional_edges("request_approval", route_decision)  # 审批后按决定分流
builder.add_edge("execute_sql", END)  # 模拟执行后结束
builder.add_edge("reject_sql", END)  # 拒绝后结束


@lru_cache(maxsize=1)  # 一个进程内复用同一张图和 SQLite 连接
def get_graph():  # 首次请求时才创建检查点存储并编译图
    DATA.mkdir(parents=True, exist_ok=True)  # 确保检查点目录存在
    connection = sqlite3.connect(DATA / "checkpoints.sqlite", check_same_thread=False)  # 允许 FastAPI 工作线程使用连接
    return builder.compile(checkpointer=SqliteSaver(connection))  # 绑定持久化器以支持跨请求恢复

# 4. 定义接口请求参数模型（触发任务 & 人工审批恢复）
class StartHitlRequest(BaseModel):  # 定义 /start 接口的请求体
    thread_id: str | None = Field(  # 可由调用方指定易读任务 ID
        default=None,  # 未提供时由服务端生成 UUID
        min_length=1,  # 提供时不接受空字符串
        max_length=64,  # 限制任务 ID 长度
        pattern=r"^[A-Za-z0-9_-]+$",  # 只允许字母、数字、下划线和连字符
        description="可自定义易读 ID；每次新任务换一个。省略时自动生成。",  # Swagger 字段说明
    )  # 结束任务 ID 字段定义
    sql_command: str = Field(  # 定义要展示给审批人的 SQL 文本
        default=EXAMPLE_SQL,  # Swagger 及空请求使用模拟 SQL
        min_length=1,  # 禁止空 SQL
        max_length=2000,  # 限制请求长度
        description="待审批的 SQL；本示例不会连接数据库执行",  # 告知调用方不会执行真实 SQL
    )  # 结束 SQL 字段定义
    model_config = ConfigDict(json_schema_extra={"example": {  # 设置 /start 请求体的 Swagger 示例
        "thread_id": EXAMPLE_THREAD_ID,  # 示例使用易读的任务 ID
        "sql_command": EXAMPLE_SQL,  # 示例使用模拟数据表
    }})  # 结束 Swagger 示例配置

class ResumeHitlRequest(BaseModel):  # 定义 /resume 接口的请求体
    thread_id: str = Field(min_length=1, description="与 /start 返回的 thread_id 一致；示例 ID 须先通过 /start 创建")  # 指定待恢复的任务
    decision: Literal["approve", "reject"]  # 只能明确批准或拒绝，不能省略
    model_config = ConfigDict(json_schema_extra={  # 设置 /resume 请求体的 Swagger 默认示例
        "example": {"thread_id": EXAMPLE_THREAD_ID, "decision": "approve"},  # 默认展示批准的填写方式
    })  # 结束 Swagger 示例配置


class ApprovalRequestDetail(BaseModel):  # 描述暂停时返回给审批人的信息
    warning: str  # 审批提示
    sql: str  # 实际等待审批的 SQL
    simulation: bool  # 标记本例只是模拟执行


class StartHitlResponse(BaseModel):  # 定义 /start 成功后的响应结构
    thread_id: str  # 返回供 /resume 使用的任务 ID
    status: Literal["approval_required"]  # 表示图已暂停并等待人工决定
    approval_request: ApprovalRequestDetail  # 返回待审批内容
    model_config = ConfigDict(json_schema_extra={"example": {  # 设置 /start 响应的 Swagger 示例
        "thread_id": EXAMPLE_THREAD_ID,  # 与请求示例的任务 ID 对应
        "status": "approval_required",  # 示例状态为等待审批
        "approval_request": {  # 展示审批人需要核对的内容
            "warning": "请核对 SQL 内容，确认是否批准这项模拟操作。",  # 审批提示示例
            "sql": EXAMPLE_SQL,  # 待审批的模拟 SQL 示例
            "simulation": True,  # 明确不连接真实数据库
        },  # 结束待审批内容示例
    }})  # 结束 Swagger 示例配置


class ResumeHitlResponse(BaseModel):  # 定义 /resume 完成后的响应结构
    thread_id: str  # 标识被恢复的任务
    decision: Literal["approve", "reject"]  # 回显最终采用的审批决定
    status: str  # 说明模拟执行或拒绝的结果
    simulated: bool  # 告知调用方没有真实数据库操作
    model_config = ConfigDict(json_schema_extra={"example": {  # 设置 /resume 响应的 Swagger 默认示例
        "thread_id": EXAMPLE_THREAD_ID,  # 与启动请求示例一致
        "decision": "approve",  # 默认展示批准结果
        "status": f"已批准，模拟执行以下 SQL（未连接数据库）：{EXAMPLE_SQL}",  # 展示模拟执行说明
        "simulated": True,  # 标明该响应只表示模拟执行
    }})  # 结束 Swagger 示例配置

# 5. FastAPI 测试路由 1：启动任务并在高危操作处挂起
@router.post(  # 注册启动审批的 POST 接口
    "/start",  # 接口路径为 /lesson/hitl/start
    response_model=StartHitlResponse,  # 用响应模型生成 OpenAPI 并校验返回结构
    summary="提交模拟 SQL 并等待人工审批",  # Swagger 接口摘要
    responses={409: {"description": "自定义任务 ID 已存在", "content": {  # 文档化重复 ID 的错误响应
        "application/json": {"example": {"detail": "该 thread_id 已存在，请换一个"}},  # 409 响应示例
    }}},  # 结束额外响应声明
)  # 结束路由装饰器
def start_hitl(req: StartHitlRequest) -> StartHitlResponse:  # 接收模拟 SQL 并创建待审批任务
    thread_id = req.thread_id or str(uuid4())  # 优先用指定 ID，否则自动生成
    config = {"configurable": {"thread_id": thread_id}}  # 用任务 ID 定位检查点
    log({"config": config})  # 在服务端日志打印配置，不中断流程
    graph = get_graph()  # 获取带 SQLite 检查点的图
    if graph.get_state(config).values:  # 检查该任务 ID 是否已被使用
        raise HTTPException(status_code=409, detail="该 thread_id 已存在，请换一个")  # 防止覆盖旧审批
    result = graph.invoke({"sql_command": req.sql_command}, config=config)  # 执行至 interrupt 并保存待审批状态
    interrupts = result.get("__interrupt__", ())  # 读取图返回的中断信息
    if not interrupts:  # 固定流程预期必须产生审批中断
        raise HTTPException(status_code=500, detail="审批流程未产生预期的中断")  # 异常时不伪装成成功
    return StartHitlResponse(  # 返回任务 ID 和审批详情
        thread_id=thread_id,  # 供后续 /resume 使用
        status="approval_required",  # 明确当前仍在等待审批
        approval_request=ApprovalRequestDetail.model_validate(interrupts[0].value),  # 校验并返回中断载荷
    )  # 完成启动接口响应

# 6. FastAPI 测试路由 2：人工确认后携带相同 thread_id 恢复执行
@router.post(  # 注册恢复审批的 POST 接口
    "/resume",  # 接口路径为 /lesson/hitl/resume
    response_model=ResumeHitlResponse,  # 声明成功响应结构
    summary="批准或拒绝待审批的模拟 SQL",  # Swagger 接口摘要
    responses={  # 补充 Swagger 成功分支和错误分支示例
        200: {"content": {"application/json": {"examples": {  # 为成功响应提供可切换示例
            "approved": {"summary": "批准后模拟执行", "value": {  # 批准分支示例
                "thread_id": EXAMPLE_THREAD_ID,  # 与启动示例对应的任务 ID
                "decision": "approve",  # 人工决定为批准
                "status": f"已批准，模拟执行以下 SQL（未连接数据库）：{EXAMPLE_SQL}",  # 返回模拟执行说明
                "simulated": True,  # 明确没有真实执行
            }},  # 结束批准示例
            "rejected": {"summary": "拒绝后不执行", "value": {  # 拒绝分支示例
                "thread_id": EXAMPLE_THREAD_ID,  # 与启动示例对应的任务 ID
                "decision": "reject",  # 人工决定为拒绝
                "status": "已拒绝：未执行 SQL。",  # 返回未执行说明
                "simulated": True,  # 仍标记为模拟流程
            }},  # 结束拒绝示例
        }}}},  # 结束 200 响应示例
        409: {"description": "任务不存在或已完成审批", "content": {  # 文档化无待审批任务的错误
            "application/json": {"example": {"detail": "该 thread_id 没有待审批操作"}},  # 409 响应示例
        }},  # 结束 409 响应声明
    },  # 结束额外响应定义
)  # 结束路由装饰器
def resume_hitl(req: ResumeHitlRequest = Body(openapi_examples={  # 接收审批决定并给出 Swagger 请求示例
    "approve": {"summary": "批准", "value": {"thread_id": EXAMPLE_THREAD_ID, "decision": "approve"}},  # 批准请求示例
    "reject": {"summary": "拒绝", "value": {"thread_id": EXAMPLE_THREAD_ID, "decision": "reject"}},  # 拒绝请求示例
})) -> ResumeHitlResponse:  # 完成请求体示例配置并声明响应类型
    config = {"configurable": {"thread_id": req.thread_id}}  # 用同一个任务 ID 找回检查点
    graph = get_graph()  # 复用含持久化检查点的图
    snapshot = graph.get_state(config)  # 读取该任务的当前状态
    if not snapshot.tasks or not any(task.interrupts for task in snapshot.tasks):  # 确认确实存在待审批中断
        raise HTTPException(status_code=409, detail="该 thread_id 没有待审批操作")  # 拒绝未知或已完成任务
    result = graph.invoke(Command(resume=req.decision), config=config)  # 将人工决定交给中断节点并继续执行
    return ResumeHitlResponse(  # 返回审批后的最终状态
        thread_id=req.thread_id,  # 回显被审批的任务 ID
        decision=result["decision"],  # 回显图中采用的审批决定
        status=result["status"],  # 返回对应分支的模拟执行结果
        simulated=True,  # 再次明确没有真实数据库操作
    )  # 完成恢复接口响应

# 7. 本地命令行直接运行测试
if __name__ == "__main__":  # 直接运行文件时执行本地演示
    pending = start_hitl(StartHitlRequest())  # 创建默认模拟 SQL 的审批任务
    print(pending)  # 打印待审批任务与任务 ID
    print(resume_hitl(ResumeHitlRequest(thread_id=pending.thread_id, decision="approve")))  # 演示批准并恢复任务
