from fastapi import APIRouter, HTTPException  # 导入 FastAPI 路由器组件
from pydantic import BaseModel  # 导入 Pydantic 定义请求体
from langchain_core.tools import tool  # 导入工具装饰器
from deepagents import create_deep_agent  # 导入 deepagents 的核心创建函数
from app.api.langchain.deepseek import get_deepseek_model

# 创建当前模块的 FastAPI 路由实例
router = APIRouter(prefix="/lesson/multi-agent", tags=["05-多智能体协作"])

# 2. 定义专属于研发子 Agent 的工具
@tool
def check_api_latency(service_name: str) -> str:
    """查询指定微服务的当前接口平均延迟"""
    return f"服务 {service_name} 当前 P99 延迟为 42ms，状态健康。"  # 模拟监控查询结果

# 3. 定义两个专职 SubAgent 配置字典（职责隔离，互不干扰上下文）
research_subagent = {
    "name": "tech-researcher",  # 子 Agent 唯一标识名称
    "description": "负责技术方案调研与架构优缺点对比的专家",  # 主 Agent 靠此描述决定何时派发任务
    "system_prompt": "你是一名资深技术调研员，回答必须条理清晰、分点列出核心结论。",  # 子 Agent 专属人设
}

ops_subagent = {
    "name": "ops-monitor",  # 运维监控子 Agent
    "description": "负责查询微服务接口延迟与线上运行状态的运维专家",  # 任务路由依据
    "system_prompt": "你是一名 SRE 运维工程师，请调用工具核查服务状态并简明汇报。",  # 专属人设
    "tools": [check_api_latency],  # 仅把监控工具挂载给运维子 Agent，避免主 Agent 工具过载
}

# 4. 创建主协调 Agent（Supervisor），自动内置 task 工具来调度子 Agent
supervisor_agent = None


def get_supervisor_agent():
    global supervisor_agent
    if supervisor_agent is None:
        supervisor_agent = create_deep_agent(
            model=get_deepseek_model(),
            system_prompt="你是研发团队负责人。收到复杂需求时，请合理拆分并委派给对应的 subagent 处理，最后汇总结果回复用户。",
            subagents=[research_subagent, ops_subagent],
        )
    return supervisor_agent

# 5. 定义接口请求参数模型
class MultiAgentRequest(BaseModel):
    query: str = "帮我查一下 user-service 的接口延迟，顺便对比一下 Redis 和 Milvus 的核心定位区别。"

# 6. 定义 FastAPI 测试路由
@router.post("/run", summary="运行多智能体协作 Demo")
def run_multi_agent(req: MultiAgentRequest):
    try:
        result = get_supervisor_agent().invoke({"messages": [{"role": "user", "content": req.query}]})  # 启动多智能体协作
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "reply": result["messages"][-1].content  # 返回主 Agent 最终汇总回复
    }

# 7. 本地命令行直接运行测试
if __name__ == "__main__":
    print(run_multi_agent(MultiAgentRequest()))
