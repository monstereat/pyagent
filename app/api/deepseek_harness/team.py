"""先看 runTeam。老板只要一份简报，销售和库存分别去查自己有权看的资料。"""

from time import perf_counter
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, Field, model_validator

from .context import Context, PluginContext, PluginManager
from .runtime import (
    ReactLoopAgent, ApprovalPlugin, DATA_ROOT, FakeLLM, SandboxPlugin, SystemPromptPlugin, ToolsPlugin,
)
from .session import SessionStore
from .tools import ToolDefinition


class TeamRequest(BaseModel, extra="forbid"):
    # 先选 sales，再换成 team，观察报告里多了谁查到的资料。
    profile: Literal["sales", "team"] = "team"
    # 关掉计时后，两位助手仍能工作，只有耗时记录会消失。
    monitor: bool = Field(default=True, strict=True)
    # 打开后，让销售助手额外尝试一次它没有权限的操作。
    try_inventory_as_sales: bool = Field(default=False, strict=True)

    # 两个助手都在场时，才好对比“库存能查，销售为什么不能查”。
    @model_validator(mode="after")
    def checkTeam(self):
        if self.try_inventory_as_sales and self.profile != "team":
            raise ValueError("请选 team，先装好库存工具，再做权限对照实验")
        return self


# 主任务只负责分工和汇总。它不必知道库存数字是怎么查到的。
async def runTeam(req: TeamRequest):
    # 每次实验单独安装插件，避免上一次的权限和计时记录影响这次结果。
    root = Context()
    manager = PluginManager(root)
    bundles = list(PROFILES[req.profile])
    if req.monitor:
        bundles.append("timing")
    # 把选中的插件一次交给安装器。它会先准备工具，再装依赖工具的插件。
    plugins = []
    for bundle in bundles:
        plugins.extend(plugin() for plugin in BUNDLES[bundle])

    try:
        manager.mount(plugins)
        # 两位助手用同一批工具，但各自只拿到完成本职工作需要的权限。
        sales = await runChild(root, "销售", "read_sales_data")
        children = [sales]
        if req.profile == "team":
            children.append(await runChild(root, "库存", "read_inventory"))

        # 直接点名调用被隐藏的工具，验证执行前那道权限检查。只在库存工具已安装时演示。
        probe = None
        if req.try_inventory_as_sales:
            probe = await root.get("tool_runtime").execute(
                {"id": uuid4().hex, "name": "read_inventory", "args": {}}, scope=sales["scope"]
            )

        # 老板只看各自的结论。其他字段留给学习者核对分工和执行过程。
        return {
            "report": "\n".join(child["reply"] for child in children),
            "children": children,
            "permission_check": probe,
            "timings": root.get("timings") if req.monitor else [],
            "bundles": bundles,
            "plugins": root.plugin_names.copy(),
        }
    finally:
        # 本次请求结束，计时插件也不再监听后续工具调用。
        manager.dispose()


# 每个助手有自己的会话和模型。公共工具从上级借用，工作记录各自保存。
async def runChild(root: Context, role: str, tool_name: str):
    child = root.fork({"llm": ReaderModel()})  # 自己用自己的模型，其他服务沿用主任务的。
    session = child.get("sessions").create()  # 分开记录，库存助手读不到销售助手的对话。
    # 用会话编号区分两个助手，给销售加的限制不会改到库存助手身上。
    scope = session.session_id
    tools = child.get("tools")
    tools.restrict(scope, allow=[tool_name])  # 这个助手只能用分给自己的那一件工具。

    # 复用原来的循环。模型先提出查资料的要求，工具把资料交回来，模型再给出结论。
    loop = ReactLoopAgent(llm=child.get("llm"), tools=tools, tool_runtime=child.get("tool_runtime"),
                     events=child.events, system_prompt=child.get("system_prompt"))
    loop.inject(f"请汇报本周的{role}情况。")
    result = await loop.turn(session, agent_scope=scope)
    return {"role": role, "scope": scope, "tools": [t["name"] for t in tools.schemas(scope)],
            "reply": result["reply"]}


# 用本地模型演示分工。每个助手只看得到一件工具，所以不用碰运气等模型选对。
class ReaderModel(FakeLLM):
    async def complete(self, messages, tool_schemas):
        if messages[-1]["role"] == "tool":
            # 收到资料就直接交回主任务，不申请写文件。
            return {"content": messages[-1]["content"], "tool_calls": []}
        # 第一次来还没有资料，请程序执行自己能用的工具。
        return {"content": "", "tool_calls": [
            {"id": uuid4().hex, "name": tool_schemas[0]["name"], "args": {}}
        ]}


# 新增库存能力只需注册一件工具，销售工具仍然用 /run 里那一件。
class InventoryPlugin:
    name = "inventory"
    inject = ("tools",)

    def apply(self, ctx: PluginContext):
        ctx.require("tools").register(ToolDefinition(
            name="read_inventory", description="查询示例仓库余量", effect="read",
            handler=lambda args: "库存明细：商品 B 还剩 3 件。",
        ))


# 给现有工具加计时。读销售和查库存的函数都不用改。
class TimingPlugin:
    name = "tool-timer"
    inject = ("tool_runtime",)

    def apply(self, ctx: PluginContext):
        timings = []
        ctx.provide("timings", timings)

        async def measure(request, next_):
            start = perf_counter()
            # 关键是这一句。把请求交给原来的工具，等它办完再算耗时。
            result = await next_(request)
            elapsed = (perf_counter() - start) * 1000
            timings.append({"tool": request["call"]["name"], "ms": round(elapsed, 4)})
            # 把原来的结果交还助手，计时不会改动报告内容。
            return result

        # 权限检查通过后才会进入 tools/execute，被拦下的尝试不会计入耗时。
        ctx.onWaterfall("tools/execute", measure)


# 单独存放短任务的日志，避免拿助手的编号去审批普通周报。
class TeamSessionsPlugin:
    name = "team-sessions"

    def apply(self, ctx: PluginContext):
        ctx.provide("sessions", SessionStore(DATA_ROOT / "team-sessions"))


# Bundle 把常一起安装的插件放在一组。比如基础工具和它的写入保护一起装。
BUNDLES = {
    "base": [TeamSessionsPlugin, SystemPromptPlugin, ToolsPlugin, ApprovalPlugin, SandboxPlugin],
    "stock": [InventoryPlugin],
    "timing": [TimingPlugin],
}

# Profile 决定这次选哪几组。要加库存查询，只多装 stock 这一组。
PROFILES = {"sales": ["base"], "team": ["base", "stock"]}
