from typing import TypedDict  # 导入状态类型定义
from fastapi import APIRouter, HTTPException  # 导入 FastAPI 路由器组件
from pydantic import BaseModel, Field  # 导入 Pydantic 定义结构化评审和请求体
from langgraph.graph import StateGraph, START, END  # 导入状态图核心组件
from app.api.langchain.deepseek import get_deepseek_model
from app.debug import log

# 创建当前模块的 FastAPI 路由实例
router = APIRouter(prefix="/lesson/reflection", tags=["04-反思自检"])

# 2. 定义评审节点的结构化输出
class ReviewResult(BaseModel):
    passed: bool = Field(description="文案是否切题、自然、通顺")
    feedback: str = Field(description="如果不通过，给出具体的内容修改建议")

# 3. 定义状态结构
class ReflectionState(TypedDict):
    task: str       # 原始创作任务
    required_keywords: list[str]  # 必须包含的关键词
    max_chars: int  # 字符上限，包含标点和空格
    draft: str      # 当前生成的文案
    feedback: str   # 评审员的修改意见
    passed: bool    # 是否通过审核
    revision: int   # 当前修改次数（防止死循环）

# 4. 生成节点：初次撰写或根据意见重写
def generate_node(state: ReflectionState) -> dict:
    revision = state.get("revision", 0) + 1  # 迭代次数加 1
    constraints = f"必须包含关键词：{', '.join(state['required_keywords']) or '无'}；最多 {state['max_chars']} 个字符（含标点和空格）。"
    if state.get("feedback"):  # 如果存在上一轮的修改意见
        prompt = f"任务：{state['task']}\n硬性要求：{constraints}\n上一版：{state['draft']}\n修改意见：{state['feedback']}\n请重写："
    else:  # 首次生成
        prompt = f"任务：{state['task']}\n硬性要求：{constraints}\n请直接给出文案："
    res = get_deepseek_model(temperature=0.3).invoke(prompt)  # 调用 DeepSeek 生成
    log({'返回数据': res, 'stop': True})
    return {"draft": res.content, "revision": revision}  # 更新草稿和迭代次数

# 5. 反思评审节点：严格检查草稿是否达标
def reflect_node(state: ReflectionState) -> dict:
    draft = state["draft"]
    missing = [keyword for keyword in state["required_keywords"] if keyword not in draft]
    issues = []
    if missing:
        issues.append(f"缺少关键词：{', '.join(missing)}")
    if len(draft) > state["max_chars"]:
        issues.append(f"文案共 {len(draft)} 个字符，超过 {state['max_chars']} 个字符的上限")
    if issues:
        return {"passed": False, "feedback": "；".join(issues)}

    critic_llm = get_deepseek_model(temperature=0.3).with_structured_output(ReviewResult)  # 强制输出审核结果
    prompt = f"任务：{state['task']}\n待审核文案：{draft}\n关键词和字符数已通过程序检查。只评审是否切题、自然、通顺；不通过时给出具体修改意见。"
    review = critic_llm.invoke(prompt)  # 执行审核
    return {"passed": review.passed, "feedback": review.feedback}  # 写入审核状态

# 6. 条件边：审核通过或达到最大重试次数（3次）则结束，否则打回重写
def check_review(state: ReflectionState) -> str:
    if state["passed"] or state["revision"] >= 3:  # 满足通过条件或已达上限
        return END  # 结束流程
    return "generate"  # 打回生成节点重写

# 7. 构建并编译图
builder = StateGraph(ReflectionState)  # 创建图构建器
builder.add_node("generate", generate_node)  # 注册生成节点
builder.add_node("reflect", reflect_node)  # 注册反思节点

builder.add_edge(START, "generate")  # 起点 -> 生成
builder.add_edge("generate", "reflect")  # 生成 -> 反思审核
builder.add_conditional_edges("reflect", check_review)  # 审核后决定结束还是重写

graph = builder.compile()  # 编译图

# 8. 定义接口请求参数模型
class ReflectionRequest(BaseModel):
    task: str = "写一句求职自我介绍"
    required_keywords: list[str] = Field(default_factory=lambda: ["Python", "LangGraph"])
    max_chars: int = Field(default=35, ge=1, description="最多字符数，包含标点和空格")

# 9. 定义 FastAPI 测试路由
@router.post("/run", summary="运行反思自检 Demo")
def run_reflection(req: ReflectionRequest):
    try:
        result = graph.invoke({"task": req.task, "required_keywords": req.required_keywords, "max_chars": req.max_chars})
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    return {
        "final_draft": result["draft"],      # 返回最终定稿
        "passed": result["passed"],          # 返回是否通过审核
        "revision_count": result["revision"] - 1,  # 返回实际重写次数，不包含初稿
        "last_feedback": result["feedback"]  # 返回最后一轮评审意见
    }

# 10. 本地命令行直接运行测试
if __name__ == "__main__":
    print(run_reflection(ReflectionRequest()))
