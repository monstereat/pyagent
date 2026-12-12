# 注册业务工具，在审批和去重校验后执行。
"""Tool registry and Core-owned tool runtime for the Agnes learning demo."""
# 推迟求值类型注解，使注解可引用后面才定义的类型。
from __future__ import annotations

# 导入 `re`，供本模块调用。
import re
# 从 `dataclasses` 导入 `dataclass`。
from dataclasses import dataclass
# 从 `typing` 导入 `Any`、`Callable`、`Literal`。
from typing import Any, Callable, Literal

# 从 `.store` 导入 `PROJECT_ROOT`、`REPORT_ROOT`、`RunStore`。
from .store import PROJECT_ROOT, REPORT_ROOT, RunStore

# 将从`Literal`取构造有序元组保存到 `ToolEffect`。
ToolEffect = Literal["read", "write"]
# 将从`Callable`取构造有序元组保存到 `ToolHandler`。
ToolHandler = Callable[[str, dict[str, Any]], dict[str, Any]]


# 传入`frozen`：`True`。
@dataclass(frozen=True)
# 声明 `ToolSpec`，把相关状态和操作放在一起。
class ToolSpec:
    # 声明名称的类型。
    name: str
    # 声明供文档或模型阅读的说明的类型。
    description: str
    # 声明已记录的工具副作用的类型。
    effect: ToolEffect
    # 声明`requires_approval`的类型。
    requires_approval: bool
    # 声明事件处理器的类型。
    handler: ToolHandler


# 声明 `ToolRegistry`，把相关状态和操作放在一起。
class ToolRegistry:
    # 文档字符串，说明当前类或函数的职责。
    """Host-assembled allow-list. The model or Loop cannot invent executable tools."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self):
        # 声明`self._tools`的类型，初始值由按下列键值组装字典给出。
        self._tools: dict[str, ToolSpec] = {}

    # 定义函数 `register`，将定义登记到注册表。
    def register(self, spec: ToolSpec) -> None:
        # 只有满足 `spec.name in self._tools` 才进入此分支。
        if spec.name in self._tools:
            # 报告参数、保存的状态或配置不符合预期。
            raise ValueError(f"工具重复注册：{spec.name}")
        # 将`spec`保存到 `self._tools[spec.name]`。
        self._tools[spec.name] = spec

    # 定义函数 `resolve`，规范化路径，处理相对路径与符号链接。
    def resolve(self, name: str) -> ToolSpec | None:
        # 向调用方返回按键读取字典值，缺少该键时使用默认值。
        return self._tools.get(name)

    # 定义函数 `catalog`。
    def catalog(self) -> list[dict[str, str]]:
        # 向调用方返回遍历来源并按表达式提取所需数据。
        return [
            # 在当前字典中设置名称：工具的名称。
            {"name": tool.name, "description": tool.description, "effect": tool.effect}
            # 为前面的推导表达式逐项提供输入。
            for tool in self._tools.values()
        # 结束当前参数列表或数据容器，回到外层表达式。
        ]


# 声明 `ToolRuntime`，把相关状态和操作放在一起。
class ToolRuntime:
    # 文档字符串，说明当前类或函数的职责。
    """The only dispatch path: allow-list -> policy -> approval -> execute -> persist result."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, registry: ToolRegistry, store: RunStore):
        # 将注册表保存到 `self.registry`。
        self.registry = registry
        # 将存储保存到 `self.store`。
        self.store = store

    # 定义函数 `execute`，执行指定的数据库语句或工具逻辑。
    def execute(
        # 声明参数`self`及其预期类型。
        self,
        # 声明参数运行标识及其预期类型。
        run_id: str,
        # 声明参数工具执行标识及其预期类型。
        invocation_id: str,
        # 声明参数名称及其预期类型。
        name: str,
        # 声明参数工具参数及其预期类型。
        args: dict[str, Any],
    # 从`dict`取构造有序元组。
    ) -> dict[str, Any]:
        # 根据稳定的执行标识查询已保存的结果，恢复运行时可以复用。
        cached = self.store.get_effect(invocation_id)
        # 已有执行记录时，先核对它属于当前运行和工具，再使用缓存结果。
        if cached:
            # 只有满足 `cached['run_id'] != run_id or cached['tool_name'] != name` 才进入此分支。
            if cached["run_id"] != run_id or cached["tool_name"] != name:
                # 报告参数、保存的状态或配置不符合预期。
                raise ValueError("invocation_id 与原始工具调用不匹配")
            # 向调用方返回按下列键值组装字典。
            return {"status": "completed", "result": cached["result"], "cached": True}

        # 将规范化路径，处理相对路径与符号链接保存到 `spec`。
        spec = self.registry.resolve(name)
        # 只有满足 `spec is None` 才进入此分支。
        if spec is None:
            # 调用 `record_event`。
            self.store.record_event(run_id, "tool_denied", {
                # 在当前字典中设置工具执行标识：工具执行标识。
                "invocation_id": invocation_id,
                # 在当前字典中设置工具：名称。
                "tool": name,
                # 在当前字典中设置原因：文本 `tool_not_registered`。
                "reason": "tool_not_registered",
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 向调用方返回按下列键值组装字典。
            return {"status": "denied", "reason": "tool_not_registered"}

        # 只有声明为写操作且要求审批的工具，才查询审批记录。
        if spec.effect == "write" and spec.requires_approval:
            # 将调用 `get_decision`保存到 `verdict`。
            verdict = self.store.get_decision(invocation_id)
            # 只有满足 `verdict is None` 才进入此分支。
            if verdict is None:
                # 调用 `record_event`。
                self.store.record_event(run_id, "tool_approval_required", {
                    # 在当前字典中设置工具执行标识：工具执行标识。
                    "invocation_id": invocation_id,
                    # 在当前字典中设置工具：名称。
                    "tool": name,
                    # 在当前字典中设置已记录的工具副作用：`spec`的已记录的工具副作用。
                    "effect": spec.effect,
                # 结束当前参数列表或数据容器，回到外层表达式。
                })
                # 向调用方返回按下列键值组装字典。
                return {"status": "approval_required", "invocation_id": invocation_id}
            # 只有满足 `verdict != 'approved'` 才进入此分支。
            if verdict != "approved":
                # 向调用方返回按下列键值组装字典。
                return {"status": "rejected", "invocation_id": invocation_id}

        # 调用 `record_event`。
        self.store.record_event(run_id, "tool_started", {
            # 在当前字典中设置工具执行标识：工具执行标识。
            "invocation_id": invocation_id,
            # 在当前字典中设置工具：名称。
            "tool": name,
            # 在当前字典中设置已记录的工具副作用：`spec`的已记录的工具副作用。
            "effect": spec.effect,
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
        # 尝试执行下方逻辑，发生异常时转交对应处理分支。
        try:
            # 将调用 `handler`保存到 `result`。
            result = spec.handler(run_id, args)
            # 将本次副作用的结果持久化，供之后恢复或重试时去重。
            saved = self.store.save_effect(run_id, invocation_id, name, result)
        # 捕获 `Exception`，按此分支处理。
        except Exception as exc:
            # 调用 `record_event`。
            self.store.record_event(run_id, "tool_failed", {
                # 在当前字典中设置工具执行标识：工具执行标识。
                "invocation_id": invocation_id,
                # 在当前字典中设置工具：名称。
                "tool": name,
                # 在当前字典中设置错误：将变量插入模板生成文本。
                "error": f"{type(exc).__name__}: {exc}",
            # 结束当前参数列表或数据容器，回到外层表达式。
            })
            # 把当前异常继续向上传递。
            raise

        # 调用 `record_event`。
        self.store.record_event(run_id, "tool_completed", {
            # 在当前字典中设置工具执行标识：工具执行标识。
            "invocation_id": invocation_id,
            # 在当前字典中设置工具：名称。
            "tool": name,
            # 在当前字典中设置`cached`：`False`。
            "cached": False,
        # 结束当前参数列表或数据容器，回到外层表达式。
        })
        # 向调用方返回按下列键值组装字典。
        return {"status": "completed", "result": saved["result"], "cached": False}


# 定义函数 `lookup_business_context`。
def lookup_business_context(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    # 文档字符串，说明当前类或函数的职责。
    """Return fictional local fixture data; this is not a real commerce connector."""
    # 向调用方返回按下列键值组装字典。
    return {
        # 在当前字典中设置`source`：文本 `local-demo-fixture`。
        "source": "local-demo-fixture",
        # 在当前字典中设置`period`：文本 `本周对比上周`。
        "period": "本周对比上周",
        # 在当前字典中设置`sales`：按下列键值组装字典。
        "sales": {"last_week": 100000, "this_week": 82000, "change_percent": -18},
        # 在当前字典中设置`traffic_change_percent`：`-3`。
        "traffic_change_percent": -3,
        # 在当前字典中设置`conversion_change_percent`：`-15`。
        "conversion_change_percent": -15,
        # 在当前字典中设置`refund_rate_change_points`：`2`。
        "refund_rate_change_points": 2,
        # 在当前字典中设置`inventory_note`：文本 `主推商品 A 曾缺货两天`。
        "inventory_note": "主推商品 A 曾缺货两天",
        # 在当前字典中设置用户问题：从转换为字符串取`:500`。
        "query": str(args.get("query", ""))[:500],
    # 结束当前参数列表或数据容器，回到外层表达式。
    }


# 定义函数 `publish_report`。
def publish_report(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    # 文档字符串，说明当前类或函数的职责。
    """Write only to this demo's generated reports directory."""
    # 将从工具参数读取正文保存到 `content`。
    content = args.get("content")
    # 只有满足 `not isinstance(content, str) or not content.strip()` 才进入此分支。
    if not isinstance(content, str) or not content.strip():
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("报告内容不能为空")
    # 只有满足 `len(content) > 20000` 才进入此分支。
    if len(content) > 20000:
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("报告超过 20000 字符限制")
    # 只有满足 `not re.fullmatch('[a-f0-9]{32}', run_id)` 才进入此分支。
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        # 报告参数、保存的状态或配置不符合预期。
        raise ValueError("非法 run_id")

    # 按需创建目录。
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    # 将`REPORT_ROOT / f'{run_id}.md'`保存到 `target`。
    target = REPORT_ROOT / f"{run_id}.md"
    # 将调用 `with_suffix`保存到 `temporary`。
    temporary = target.with_suffix(".md.tmp")
    # 按指定编码写入文本。
    temporary.write_text(content, encoding="utf-8")
    # 替换内容或替换目标文件。
    temporary.replace(target)
    # 向调用方返回按下列键值组装字典。
    return {
        # 在当前字典中设置`saved`：`True`。
        "saved": True,
        # 在当前字典中设置路径：转换为字符串。
        "path": str(target.relative_to(PROJECT_ROOT)),
        # 在当前字典中设置`characters`：计算元素或字符数量。
        "characters": len(content),
    # 结束当前参数列表或数据容器，回到外层表达式。
    }


# 定义函数 `register_demo_tools`。
def register_demo_tools(registry: ToolRegistry) -> None:
    # 将定义登记到注册表。
    registry.register(ToolSpec(
        # 传入名称：文本 `lookup_business_context`。
        name="lookup_business_context",
        # 传入供文档或模型阅读的说明：文本 `读取本地模拟销售数据，只读工具。`。
        description="读取本地模拟销售数据，只读工具。",
        # 传入已记录的工具副作用：文本 `read`。
        effect="read",
        # 传入`requires_approval`：`False`。
        requires_approval=False,
        # 传入事件处理器：`lookup_business_context`。
        handler=lookup_business_context,
    # 结束当前参数列表或数据容器，回到外层表达式。
    ))
    # 将定义登记到注册表。
    registry.register(ToolSpec(
        # 传入名称：文本 `publish_report`。
        name="publish_report",
        # 传入供文档或模型阅读的说明：文本 `将分析报告写入 Demo 输出目录；写操作必须经过人工审批。`。
        description="将分析报告写入 Demo 输出目录；写操作必须经过人工审批。",
        # 传入已记录的工具副作用：文本 `write`。
        effect="write",
        # 传入`requires_approval`：`True`。
        requires_approval=True,
        # 传入事件处理器：`publish_report`。
        handler=publish_report,
    # 结束当前参数列表或数据容器，回到外层表达式。
    ))
