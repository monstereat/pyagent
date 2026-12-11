from typing import TypedDict  # 导入 TypedDict 用于定义状态数据结构
from fastapi import APIRouter, HTTPException  # 导入 FastAPI 路由器组件
from pydantic import BaseModel  # 导入 Pydantic 用于定义接口请求体
from langgraph.graph import StateGraph, START, END  # 导入 LangGraph 状态图核心组件
from app.api.langchain.deepseek import get_deepseek_model
from app.debug import log


# 创建当前模块的 FastAPI 路由实例（挂载到主应用后即可通过 Swagger 测试）
router = APIRouter(prefix="/lesson/workflow", tags=["01-固定工作流"])

# 2. 定义图的状态结构（所有节点共享并读写这个字典）
class WorkflowState(TypedDict):
    topic: str      # 输入的主题
    draft: str      # 第一步生成的初稿
    summary: str    # 第二步提炼的摘要

# 3. 定义节点 1：根据主题生成初稿
def generate_draft(state: WorkflowState) -> dict:
    prompt = f"请用三句话简单介绍一下：{state['topic']}"  # 构造提示词
    response = get_deepseek_model().invoke(prompt)  # 调用 DeepSeek 生成内容
    return {"draft": response.content}  # 返回更新后的状态字段

# 4. 定义节点 2：将初稿浓缩为一句话摘要
def summarize_draft(state: WorkflowState) -> dict:
    prompt = f"请把下面这段话浓缩成 20 字以内的核心摘要：\n{state['draft']}"  # 读取上一步的 draft
    response = get_deepseek_model().invoke(prompt)  # 再次调用 DeepSeek
    return {"summary": response.content}  # 返回最终摘要字段

# 5. 构建并编译状态图
builder = StateGraph(WorkflowState)  # 创建绑定了状态类型的图构建器
builder.add_node("generate_draft", generate_draft)  # 注册生成初稿节点
builder.add_node("summarize_draft", summarize_draft)  # 注册总结摘要节点

builder.add_edge(START, "generate_draft")  # 起点 -> 生成初稿
builder.add_edge("generate_draft", "summarize_draft")  # 生成初稿 -> 总结摘要（固定顺序）
builder.add_edge("summarize_draft", END)  # 总结摘要 -> 终点

graph = builder.compile()  # 编译成可执行的 Runnable 图对象

# 6. 定义接口请求参数模型
class WorkflowRequest(BaseModel):
    topic: str = "LangGraph 状态机"  # 默认测试主题

# 7. 定义 FastAPI 测试路由
@router.post("/run", summary="运行固定工作流 Demo")
def run_workflow(req: WorkflowRequest):
    try:
        log({'fast':req.topic, "stop": False})
        result = graph.invoke({"topic": req.topic})  # 传入初始状态并执行图
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "draft": result["draft"],      # 返回初稿内容
        "summary": result["summary"]   # 返回最终摘要
    }

# 8. 本地命令行直接运行测试
if __name__ == "__main__":
    print(run_workflow(WorkflowRequest()))  # 直接调用路由函数验证逻辑
