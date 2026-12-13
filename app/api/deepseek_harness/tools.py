# 以写报告为例，登记工具只告诉模型能做什么，能不能执行还要到 ToolRuntime.execute 里判断。
"""Tool registry, output contract, guards, approval seam, executor seam and
the policy-aware execution pipeline.

DSH teaching points covered:

- **output contract**: a handler returns a canonical *value*; the pipeline
  validates it against ``output_schema`` and calls ``render`` to produce the
  model-facing content. Value and content are separate.
- **scoped registry + restrict**: tools register into a scope and shadow the
  global list; ``restrict`` narrows what a scope can see.
- **monotonic guard**: guards run after the pre-execute waterfall and can only
  deny, never allow.
- **approval seam**: write approval is delegated to an ``ApprovalService``; if
  it is missing, the write is denied (never silently allowed).
- **executor seam**: the actual invocation is delegated to a ``ToolExecutor``
  (local by default), swappable per scope.
- **cancellation + concurrency**: calls carry a signal and declare whether they
  are concurrency-safe, so the loop can bound parallel dispatch.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用 JSON 在 Python 对象和可存储的文本之间转换。
import json
# 用类型标注说明这里接收可以稍后调用的函数。
from collections.abc import Callable
# 用字段描述一份记录，Python 会自动生成接收这些字段的构造方法。
from dataclasses import dataclass, field
# 判断回调有没有返回需要等待的结果，兼容同步和异步写法。
from inspect import isawaitable
# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any

# 通过事件名连接发出通知的模块和接收通知的插件。
from .events import EventBus

# 这个决定只允许同一编号的调用使用一次。
APPROVED_ONCE = "allowed-once"
# 保留会话级标签，示例里仍按具体调用编号查找。
APPROVED_SESSION = "allowed-session"
# 长期标签在这里也只存在内存中，重启不会恢复授权。
APPROVED_PERMANENT = "allowed-permanent"
# 明确拒绝时可以给模型一个确定答复。
REJECTED = "rejected"
# 尚未查到决定时需要先等待审批。
UNAVAILABLE = "unavailable"


# 根据字段生成创建工具说明所需的初始化方法。
@dataclass
# 一份工具说明同时描述模型能看到的参数和程序要执行的函数。
class ToolDefinition:
    # 模型通过这个名字发起请求。
    name: str
    # 告诉模型这个工具适合解决什么问题。
    description: str
    # 标明读还是写，审批插件会据此判断。
    effect: str
    # 真正处理参数的 Python 函数，登记时还不执行。
    handler: Callable[[dict[str, Any]], Any]
    # 每个工具独立描述它接受哪些字段。
    parameters: dict[str, Any] = field(default_factory=dict)
    # 记录期望的输出结构，当前执行流程没有自动校验它。
    output_schema: dict[str, Any] | None = None
    # 可选的转换函数，把程序用的数据讲成模型能读的文字。
    render: Callable[[dict[str, Any], Any], str] | None = None
    # 根据本次参数判断能否与其他操作同时进行。
    concurrency_safe: Callable[[dict[str, Any]], bool] | None = None

    # 保留原始结果给程序，再为模型生成一份文字。
    def render_content(self, args: dict[str, Any], value: Any) -> str:
        # 工具作者可以自己决定怎样展示数据。
        if self.render is not None:
            # 例如把销售数字和涨跌幅写成一句中文。
            return self.render(args, value)
        # 原结果已经是文字时可以直接交付。
        if isinstance(value, str):
            # 避免 JSON 序列化再给文字包一层引号。
            return value
        # 其他数据转成可读 JSON，特殊对象保留文字表示。
        return json.dumps(value, ensure_ascii=False, default=str)


# 保存已经给出的授权，下一次执行前按调用编号查询。
class ApprovalService:
    """Replaceable approval seam. Grants are bound to a call id and consumed
    once (allowed-once); session/permanent grants are not consumed."""

    # 每次创建审批服务都从未授权开始。
    def __init__(self) -> None:
        # 键是具体调用 ID，同名工具的不同调用互不借用。
        self._grants: dict[str, str] = {}

    # 由审批接口记录用户同意的范围。
    def grant(self, call_id: str, level: str = APPROVED_ONCE) -> None:
        # 同一编号再次登记时以新决定为准。
        self._grants[call_id] = level

    # 查询一次也可能消耗一次性授权。
    def ask(self, call_id: str) -> str:
        # 按原工具调用的编号查找用户给过的许可。
        level = self._grants.get(call_id)
        # 查不到时不能推断为允许。
        if level is None:
            # 提示上层需要先取得决定。
            return UNAVAILABLE
        # 一次性许可在取出时就要作废。
        if level == APPROVED_ONCE:
            # 从内存中移除记录，防止下次重复使用。
            del self._grants[call_id]
        # 仍将刚才读到的决定交给本次检查。
        return level

    # 允许调用方提前收回某次授权。
    def revoke(self, call_id: str) -> None:
        # 没有对应记录时无需再处理。
        self._grants.pop(call_id, None)


# 把怎么调用函数和是否允许调用分开，便于替换执行方式。
class ToolExecutor:
    """Execution seam: native/local by default, swappable for a sandbox or PTC."""

    # 默认使用当前进程执行工具。
    def __init__(self, name: str = "local"):
        # 记下执行方式名称，便于区分不同实现。
        self.name = name

    # 拿到通过检查的定义和参数后才运行。
    async def execute(self, definition: ToolDefinition, args: dict[str, Any]) -> Any:
        # 此处真正调用工具作者提供的处理函数。
        value = definition.handler(args)
        # 普通结果直接交回，异步结果等完成后再返回。
        return await value if isawaitable(value) else value


# 管理公共工具、特定会话工具和展示给模型的范围。
class ToolRegistry:
    """Scoped allow-list with restrictions."""

    # 分开保存工具定义和可见范围的规则。
    def __init__(self) -> None:
        # 所有会话都可以查到的工具。
        self._global: dict[str, ToolDefinition] = {}
        # 每个范围另有一份按名称索引的工具表。
        self._scoped: dict[str, dict[str, ToolDefinition]] = {}
        # 每个范围可以单独列出允许或隐藏的名称。
        self._restrictions: dict[str, dict[str, set[str]]] = {}

    # 登记能力时可以选择只给特定范围使用。
    def register(self, definition: ToolDefinition, scope: str | None = None) -> None:
        # 指定范围时找到或建立对应表，否则放到公共表。
        target = self._scoped.setdefault(scope, {}) if scope else self._global
        # 同一张表中名字必须唯一。
        if definition.name in target:
            # 拒绝悄悄替换已经注册的实现。
            raise ValueError(f"工具名称重复：{definition.name}")
        # 以后按名字即可取得完整定义。
        target[definition.name] = definition

    # 根据请求中的名字寻找实际处理函数。
    def get(self, name: str, scope: str | None = None) -> ToolDefinition | None:
        # 先看当前范围有没有自己的版本。
        if scope and name in self._scoped.get(scope, {}):
            # 同名时优先采用本范围的定义。
            return self._scoped[scope][name]
        # 没有专用版本再找公共表，找不到会得到 None。
        return self._global.get(name)

    # 为某个范围设置要展示给模型的工具名单。
    def restrict(
        self,
        scope: str,
        allow: list[str] | None = None,
        deny: list[str] | None = None,
    ) -> None:
        # 使用集合方便按名称查找，未提供的名单留空。
        self._restrictions[scope] = {
            "allow": set(allow or []),
            "deny": set(deny or []),
        }

    # 判断构建模型工具清单时是否应该展示此项。
    def allowed(self, name: str, scope: str | None) -> bool:
        # 没有指定范围时不应用局部规则。
        if scope is None:
            # 公共请求可以看到这项。
            return True
        # 找到当前范围自己的筛选要求。
        rule = self._restrictions.get(scope)
        # 没有额外配置时按默认行为展示。
        if rule is None:
            # 不因规则缺失而隐藏现有工具。
            return True
        # 同时出现在两份名单时优先看禁止名单。
        if name in rule["deny"]:
            # 明确禁止的工具不向模型展示。
            return False
        # 只要指定了允许名单，其他名字就要过滤掉。
        if rule["allow"] and name not in rule["allow"]:
            # 名单外的工具不加入本次请求。
            return False
        # 通过筛选后可附上工具说明。
        return True

    # 生成给模型看的工具描述，实际执行查找另走 get。
    def schemas(self, scope: str | None = None) -> list[dict[str, Any]]:
        # 先收集符合规则的定义。
        visible = []
        # 从公共工具开始挑选。
        for definition in self._global.values():
            # 检查当前范围能否看见该名称。
            if self.allowed(definition.name, scope):
                # 保留允许的公共工具。
                visible.append(definition)
        # 指定范围时还要查看专用工具。
        if scope:
            # 只遍历这个范围自行登记的定义。
            for definition in self._scoped.get(scope, {}).values():
                # 专用工具同样经过名单筛选。
                if self.allowed(definition.name, scope):
                    # 把允许展示的专用能力加入清单。
                    visible.append(definition)
        # 只交出名字、说明和参数格式，处理函数仍留在本地。
        return [
            {
                "name": d.name,
                "description": d.description,
                "parameters": d.parameters,
            }
            for d in visible
        ]


# 工具请求统一经过这里，才能检查权限、记录结果并交回模型。
class ToolRuntime:
    """All tool side effects pass through this one execution boundary."""

    # 接收工具目录、事件中心、可选审批服务和可替换的执行器。
    def __init__(
        self,
        registry: ToolRegistry,
        events: EventBus,
        approval: ApprovalService | None = None,
        executor: ToolExecutor | None = None,
    ) -> None:
        # 根据请求名称查找实际实现。
        self.registry = registry
        # 执行前后都允许插件参与。
        self.events = events
        # 可选的额外审批入口，未配置时不能自行批准。
        self.approval = approval
        # 没有传专用执行器就用本地实现。
        self.executor = executor or ToolExecutor()
        # 每条检查只能拦截，不能替别的检查放行。
        self.guards: list[Callable[[dict[str, Any]], str | None]] = []

    # 让插件再加一条必须满足的条件。
    def add_guard(self, guard: Callable[[dict[str, Any]], str | None]) -> None:
        """Register a monotonic guard: it can only reject, never allow."""
        # 稍后每次执行按登记顺序检查。
        self.guards.append(guard)

    # 从模型给出的工具请求出发，最终得到成功、等待或失败结果。
    async def execute(
        self,
        call: dict[str, Any],
        scope: str | None = None,
        signal: Any = None,
    ) -> dict[str, Any]:
        # 按名称和当前范围找实现，这里没有再次调用 allowed。
        definition = self.registry.get(call["name"], scope)
        # 工具不存在时不能进入执行器。
        if definition is None:
            # 带回失败原因和原调用编号，供模型调整。
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": "工具未注册或不在当前作用域内",
                "status": "failed",
                "is_error": True,
            }

        # 先准备检查所需的调用资料以及初始放行状态。
        decision = {
            "call": call,
            "definition": definition,
            "allowed": True,
            "needs_approval": False,
            "reason": None,
        }
        # 执行前先让插件做决定，例如向用户申请写入权限。
        decision = await self.events.waterfall(
            "tools/pre-execute", decision, terminal=lambda value: value
        )

        # 再逐条检查不能被插件绕过的限制。
        for guard in tuple(self.guards):
            # 返回文字说明表示这条规则要求拦截。
            reason = guard(decision)
            # 一条规则拒绝就不能继续。
            if reason:
                # 把拒绝原因作为明确结果交给调用方。
                return {
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "content": reason,
                    "status": "denied",
                    "is_error": True,
                }

        # 插件认为本次还需要人工许可。
        if decision["needs_approval"]:
            # 有额外审批服务就查原调用编号，没有就视为未获许可。
            verdict = self.approval.ask(call["id"]) if self.approval else UNAVAILABLE
            # 只有列出的许可标签可以通过。
            if verdict not in {APPROVED_ONCE, APPROVED_SESSION, APPROVED_PERMANENT}:
                # 返回等待审批，让循环暂停，工具还没有运行。
                return {
                    "tool_call_id": call["id"],
                    "name": call["name"],
                    "content": decision["reason"] or "需要人工审批",
                    "status": "approval_required",
                    "is_error": False,
                }
        # 即使不需要等待审批，也可能被其他策略拒绝。
        if not decision["allowed"]:
            # 拒绝属于已知结果，无需一直等待用户。
            return {
                "tool_call_id": call["id"],
                "name": call["name"],
                "content": decision["reason"] or "工具调用被策略拒绝",
                "status": "denied",
                "is_error": True,
            }

        # 真正执行前允许插件传入调整后的调用和定义。
        async def execute_body(payload: dict[str, Any]) -> dict[str, Any]:
            # 使用本次最终确定的参数和编号。
            active_call = payload["call"]
            # 取出本次实际选择的工具实现。
            active_definition = payload["definition"]
            # 派发前最后确认有没有收到取消标记。
            if signal is not None and getattr(signal, "cancelled", False):
                # 取消后不再调用处理函数。
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "content": "aborted before dispatch",
                    "status": "aborted",
                    "is_error": True,
                }
            # 实际运行和结果转换都有可能抛出异常。
            try:
                # 交由执行器调用函数，拿到程序可以继续处理的原始数据。
                value = await self.executor.execute(
                    active_definition, active_call.get("args", {})
                )
                # 用工具自己的显示规则把原始值转成模型可读的文字。
                content = active_definition.render_content(
                    active_call.get("args", {}), value
                )
                # 同时交回 value 和 content，避免程序再从文字中提取数字。
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "value": value,
                    "content": content,
                    "status": "completed",
                    "is_error": False,
                }
            # 工具报错时让调用方知道失败位置。
            except Exception as exc:
                # 保留错误类型和说明，交给上层决定下一步。
                return {
                    "tool_call_id": active_call["id"],
                    "name": active_definition.name,
                    "content": f"{type(exc).__name__}: {exc}",
                    "status": "failed",
                    "is_error": True,
                }

        # 插件可接管执行，全部放行后才会来到 execute_body。
        outcome = await self.events.waterfall(
            "tools/execute", {"call": call, "definition": definition},
            terminal=execute_body,
        )
        # 把运行结果交给后置插件做最后处理。
        outcome = await self.events.waterfall(
            "tools/post-execute", outcome, terminal=lambda value: value
        )
        # 通知观察者有了最终工具结果。
        self.events.emit("tools/result", outcome)
        # 让 AgentLoop 保存本次处理结果。
        return outcome

    # 询问这组参数是否适合同时执行，实际调度另行决定。
    def is_concurrency_safe(self, definition: ToolDefinition, args: dict[str, Any]) -> bool:
        # 工具作者没有声明并发行为时采取保守做法。
        if definition.concurrency_safe is None:
            # 默认不建议与其他操作并发。
            return False
        # 只有检查明确给出 True 才视为可以同时执行。
        return definition.concurrency_safe(args) is True
