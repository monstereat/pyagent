from typing import TypedDict, List  # 导入列表和字典类型注解
from fastapi import APIRouter, HTTPException  # 导入 FastAPI 路由器组件
from pydantic import BaseModel, Field  # 导入 Pydantic 定义计划列表和请求体
from langgraph.graph import StateGraph, START, END  # 导入状态图核心组件
from app.api.langchain.deepseek import get_deepseek_model
from app.debug import log

# 创建当前模块的 FastAPI 路由实例
router = APIRouter(prefix="/lesson/plan-execute", tags=["03-规划与执行"])

# 2. 定义计划列表的数据模型
class Plan(BaseModel):
    steps: List[str] = Field(description="按执行顺序拆解出的具体子任务列表（1~3步）")

class ProgressReview(BaseModel):
    completed: bool = Field(description="根据执行结果判断总目标是否已经完成")
    feedback: str = Field(description="未完成时说明具体还缺什么；已完成时可留空")

# 3. 定义状态结构
class PlanExecuteState(TypedDict):
    objective: str          # 用户的总目标
    plan: List[str]         # 尚未执行的剩余步骤列表
    past_steps: List[str]   # 已经执行完成的步骤及结果记录
    replans: int            # 已重新规划的次数
    completed: bool         # 总目标是否完成
    review_feedback: str    # 最近一次检查的意见
    final_response: str     # 最终汇总答案

MAX_REPLANS = 1

def validate_plan(steps: List[str]) -> None:
    if not 1 <= len(steps) <= 3 or any(not step.strip() for step in steps):
        raise RuntimeError("规划模型没有返回 1~3 个可执行步骤")

# 4. 规划节点（Planner）：把总目标拆成步骤列表
def planner_node(state: PlanExecuteState) -> dict:
    planner_llm = get_deepseek_model().with_structured_output(Plan)  # 强制模型输出步骤列表
    plan_obj = planner_llm.invoke(f"将以下目标拆解为1~3个清晰的执行步骤：{state['objective']}")  # 生成计划
    validate_plan(plan_obj.steps)
    log({"拆分内容": plan_obj})
    return {"plan": plan_obj.steps, "past_steps": [], "replans": 0}  # 初始化待办列表和已完成记录

# 5. 执行节点（Executor）：每次只取出计划的第一步来执行
def executor_node(state: PlanExecuteState) -> dict:
    current_step = state["plan"][0]  # 取出队首任务
    remaining_plan = state["plan"][1:]  # 剩余未执行任务
    history = "\n".join(state["past_steps"]) or "暂无"
    res = get_deepseek_model().invoke(
        f"总目标：{state['objective']}\n已完成步骤及结果：\n{history}\n请执行当前步骤：{current_step}"
    )  # 执行当前步骤
    record = f"步骤【{current_step}】-> 结果：{res.content}"  # 拼接执行记录
    return {
        "plan": remaining_plan,  # 更新剩余计划
        "past_steps": state["past_steps"] + [record]  # 追加到已完成历史
    }

# 6. 检查实际执行结果
def review_node(state: PlanExecuteState) -> dict:
    reviewer = get_deepseek_model().with_structured_output(ProgressReview)
    history = "\n".join(state["past_steps"])
    review = reviewer.invoke(
        f"总目标：{state['objective']}\n执行结果：\n{history}\n"
        "请根据实际结果判断总目标是否完成；如果没有完成，指出具体缺口。"
    )
    return {"completed": review.completed, "review_feedback": review.feedback}

# 7. 未完成时根据已有结果补充计划，最多重新规划一次
def replan_node(state: PlanExecuteState) -> dict:
    planner_llm = get_deepseek_model().with_structured_output(Plan)
    history = "\n".join(state["past_steps"])
    plan_obj = planner_llm.invoke(
        f"总目标：{state['objective']}\n已完成步骤及结果：\n{history}\n"
        f"尚未完成的原因：{state['review_feedback']}\n请只规划 1~3 个后续步骤，不要重复已完成的工作。"
    )
    validate_plan(plan_obj.steps)
    return {"plan": plan_obj.steps, "replans": state["replans"] + 1}

# 8. 汇总节点（Synthesizer）：明确说明完成状态
def summarize_node(state: PlanExecuteState) -> dict:
    history = "\n".join(state["past_steps"])  # 合并所有步骤的执行记录
    status = "已完成" if state["completed"] else "尚未确认完成"
    res = get_deepseek_model().invoke(
        f"总目标：{state['objective']}\n执行状态：{status}\n执行过程：\n{history}\n"
        f"最近一次检查意见：{state['review_feedback']}\n"
        "请总结实际结果；如果目标尚未完成，明确说明缺口，不要声称已经完成。"
    )
    return {"final_response": res.content}  # 写入最终回答

# 9. 当前计划执行完后进入结果检查
def should_continue(state: PlanExecuteState) -> str:
    return "executor" if state["plan"] else "review"

def route_after_review(state: PlanExecuteState) -> str:
    if state["completed"] or state["replans"] >= MAX_REPLANS:
        return "summarize"
    return "replan"

# 10. 构建图
builder = StateGraph(PlanExecuteState)  # 创建图构建器
builder.add_node("planner", planner_node)  # 注册规划节点
builder.add_node("executor", executor_node)  # 注册执行节点
builder.add_node("review", review_node)
builder.add_node("replan", replan_node)
builder.add_node("summarize", summarize_node)  # 注册汇总节点

builder.add_edge(START, "planner")  # 起点 -> 规划
builder.add_edge("planner", "executor")  # 规划 -> 执行第一步
builder.add_conditional_edges("executor", should_continue)  # 当前计划执行完后检查目标
builder.add_conditional_edges("review", route_after_review)
builder.add_edge("replan", "executor")
builder.add_edge("summarize", END)  # 汇总 -> 终点

graph = builder.compile()  # 编译图

# 9. 定义接口请求参数模型
class PlanExecuteRequest(BaseModel):
    objective: str = "帮我制定一个周末学习 FastAPI 的半天速成计划"  # 默认测试目标

# 10. 定义 FastAPI 测试路由
@router.post("/run", summary="运行规划与执行 Demo")
def run_plan_and_execute(req: PlanExecuteRequest):
    try:
        out = graph.invoke({"objective": req.objective})  # 启动规划与执行流程
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "past_steps": out["past_steps"],          # 返回每一步的执行记录
        "final_response": out["final_response"],  # 返回最终汇总报告
        "completed": out["completed"],
        "replan_count": out["replans"]
    }

# 11. 本地命令行直接运行测试
if __name__ == "__main__":
    print(run_plan_and_execute(PlanExecuteRequest()))
