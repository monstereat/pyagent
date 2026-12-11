from typing import TypedDict, Literal  # 导入类型注解工具
from fastapi import APIRouter, HTTPException  # 导入 FastAPI 路由器组件
from pydantic import BaseModel, Field  # 导入 Pydantic 用于请求体和结构化输出
from langgraph.graph import StateGraph, START, END  # 导入状态图核心组件
from app.api.langchain.deepseek import get_deepseek_model
from app.debug import log

# 创建当前模块的 FastAPI 路由实例
router = APIRouter(prefix="/lesson/routing", tags=["02-路由分发"])

# 2. 定义意图分类的结构化输出格式
class RouteDecision(BaseModel):
    intent: Literal["code", "chat"] = Field(description="问题类型：代码编程选 code，日常闲聊选 chat")

# 3. 定义图状态
class RouterState(TypedDict):
    query: str      # 用户输入的原始问题
    intent: str     # 识别出的意图标签
    answer: str     # 最终回复内容

# 4. 路由识别节点：轻量级判断用户意图
def classify_intent(state: RouterState) -> dict:
    structured_llm = get_deepseek_model().with_structured_output(RouteDecision)  # 绑定结构化输出规则
    decision = structured_llm.invoke(f"判断以下问题的意图：{state['query']}")  # 让模型做分类
    return {"intent": decision.intent}  # 将意图写入状态

# 5. 分支节点 A：处理编程问题
def handle_code(state: RouterState) -> dict:
    res = get_deepseek_model().invoke(f"你是一个资深架构师，请用简洁代码解答：{state['query']}")  # 专用编程提示词
    return {"answer": f"[技术专家回复]\n{res.content}"}  # 返回技术回复

# 6. 分支节点 B：处理日常闲聊
def handle_chat(state: RouterState) -> dict:
    res = get_deepseek_model().invoke(f"请用轻松幽默的语气回复：{state['query']}")  # 专用闲聊提示词
    return {"answer": f"[闲聊助手回复]\n{res.content}"}  # 返回闲聊回复

# 7. 条件路由函数：根据 state['intent'] 决定下一步走哪个节点
def route_by_intent(state: RouterState) -> str:
    log({'意图是': state, "stop": True})
    return "handle_code" if state["intent"] == "code" else "handle_chat"  # 返回目标节点名称

# 8. 组装并编译图
builder = StateGraph(RouterState)  # 初始化图构建器
builder.add_node("classify", classify_intent)  # 注册分类节点
builder.add_node("handle_code", handle_code)  # 注册编程处理节点
builder.add_node("handle_chat", handle_chat)  # 注册闲聊处理节点

builder.add_edge(START, "classify")  # 起点先进入分类节点
builder.add_conditional_edges("classify", route_by_intent)  # 根据分类结果动态分流
builder.add_edge("handle_code", END)  # 编程节点结束
builder.add_edge("handle_chat", END)  # 闲聊节点结束

graph = builder.compile()  # 编译图

# 9. 定义接口请求参数模型
class RoutingRequest(BaseModel):
    query: str = "Python 怎么反转列表？"  # 默认测试问题

# 10. 定义 FastAPI 测试路由
@router.post("/run", summary="运行路由分发 Demo")
def run_routing(req: RoutingRequest):
    try:
        result = graph.invoke({"query": req.query})  # 执行路由图
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "intent": result["intent"],  # 返回命中分支标签
        "answer": result["answer"]   # 返回对应分支的回复
    }

# 11. 本地命令行直接运行测试
if __name__ == "__main__":
    print(run_routing(RoutingRequest(query="Python 怎么反转列表？")))
    print(run_routing(RoutingRequest(query="今天深圳天气真不错呀")))
