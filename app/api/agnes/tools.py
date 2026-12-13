# 从 dispatch 读一次发布请求。先查以前有没有执行过，再查人是否同意，最后才会调用写入函数。
"""Tool allow-list, policy, and the Core-owned dispatch boundary for the Agnes demo.

Teaching point: the scheduling strategy (``ToolRuntime``) and the authority over
authorization / approval / effects (``ToolRuntimeExecution``) are two layers.
AGH keeps them separate: ``ToolRuntime`` is a replaceable dispatch provider,
while ``ToolRuntimeExecution.dispatch`` is a Core port that owns the side-effect
boundary.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 用摘要指纹比较两份内容是否发生变化。
import hashlib
# 用字段描述一份记录，Python 会自动生成接收这些字段的构造方法。
from dataclasses import dataclass
# 约定工具能接收哪些参数、返回哪些数据，以及可以声明哪些操作类型。
from typing import Any, Callable, Literal

# 让工具和保存审批的模块共用同一组权限值、存储接口和报告目录。
from .store import (
    GRANT_ONCE,
    GRANT_PERMANENT,
    GRANT_REJECTED,
    GRANT_SESSION,
    PROJECT_ROOT,
    REPORT_ROOT,
    RunStore,
)

# 告诉运行器这个工具只是读取，还是会在外面留下改动。
ToolEffect = Literal["read", "write"]
# 约定工具接收任务编号和参数，按字段交回结果。
ToolHandler = Callable[[str, dict[str, Any]], dict[str, Any]]
# 限制规则有意见时给出拒绝原因，允许时返回 None。
DenyPredicate = Callable[[dict[str, Any]], str | None]

# 给授权范围排序，用于比较用户给的许可是否达到工具的最低要求。
_GRANT_RANK = {
    GRANT_REJECTED: 0,
    GRANT_ONCE: 1,
    GRANT_SESSION: 2,
    GRANT_PERMANENT: 3,
}


# 工具登记后冻结字段，防止运行中随意改动审批要求。
@dataclass(frozen=True)
# 一份声明把工具用途、实际函数和权限规则放在一起。
class ToolSpec:
    """A tool declaration plus the policy that gates its side effects."""

    # 工作流通过它选择想使用的能力。
    name: str
    # 说明这个工具适合处理什么任务。
    description: str
    # 写操作需要额外检查，读取不经过写入审批。
    effect: ToolEffect
    # 这里只保存函数引用，通过检查后才执行。
    handler: ToolHandler
    # 没有声明时不要求这项额外授权。
    approval: str | None = None
    # 有些参数即使得到同意也不应运行，可以单独提供拒绝规则。
    deny: DenyPredicate | None = None
    # 记录重放配置，实际重复调用仍由下方的执行记录判断。
    replay: bool = False

    # 给授权相关的工具配置算一个便于比较的指纹。
    def digest(self) -> str:
        """Definition fingerprint; permanent/session grants bind to it so a
        changed definition invalidates prior grants."""
        # 名字、读写类型、审批或重放设置变化都会改变指纹，这里不包含实际调用参数。
        return hashlib.sha256(
            f"{self.name}|{self.effect}|{self.approval}|{self.replay}".encode("utf-8")
        ).hexdigest()


# 只有宿主程序在这里登记过的工具才有机会执行。
class ToolRegistry:
    """Host-assembled allow-list. The model or Loop cannot invent executable tools."""

    # 每个宿主维护自己的可用工具。
    def __init__(self):
        # 用工具名快速找到执行函数和限制。
        self._tools: dict[str, ToolSpec] = {}

    # 把能力放进目录，暂时不运行。
    def register(self, spec: ToolSpec) -> None:
        # 同一个名字不能同时指向两份声明。
        if spec.name in self._tools:
            # 拒绝覆盖旧配置，避免审批规则被误换。
            raise ValueError(f"工具重复注册：{spec.name}")
        # 登记成功后工作流可以通过名字请求它。
        self._tools[spec.name] = spec

    # 执行前按工作流给出的名字查定义。
    def resolve(self, name: str) -> ToolSpec | None:
        # 找不到时返回 None，让执行入口明确拒绝。
        return self._tools.get(name)

    # 提供便于查看的工具清单。
    def catalog(self) -> list[dict[str, str]]:
        # 展示名称、用途和限制，实际函数仍由宿主管理。
        return [
            {
                "name": tool.name,
                "description": tool.description,
                "effect": tool.effect,
                "approval": tool.approval or "none",
                "replay": tool.replay,
            }
            for tool in self._tools.values()
        ]


# 工作流通过这个对象发起调用，具体权限检查统一交给下一层。
class ToolRuntime:
    """The replaceable scheduling seam: batch/parallel strategy lives here.

    It does NOT authorize, approve, or persist effects. Those belong to the
    Core-owned :class:`ToolRuntimeExecution`.
    """

    # 接收负责实际执行的对象和批量调用配置。
    def __init__(self, execution: "ToolRuntimeExecution", max_parallel: int = 1):
        # 单次和批量调用都经过同一套审批检查。
        self.execution = execution
        # 保存并行数设置，下面的教学实现仍逐个执行。
        self.max_parallel = max_parallel

    # 处理一次来自工作流的请求。
    def execute(self, call: dict[str, Any]) -> dict[str, Any]:
        # 直接交给统一入口，不能绕过检查去调业务函数。
        return self.execution.dispatch(call)

    # 一组工具请求依次执行。
    def batch(self, calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # 按传入顺序逐个检查并收集结果，没有启动并行任务。
        return [self.execution.dispatch(call) for call in calls]


# 这里决定该复用旧结果、等待审批还是真正执行。
class ToolRuntimeExecution:
    """Core-owned dispatch: allow-list -> deny -> approval -> intent -> settle."""

    # 执行时既要查工具定义，也要查过去有没有做过。
    def __init__(self, registry: ToolRegistry, store: RunStore):
        # 根据名字核对工具和允许的操作。
        self.registry = registry
        # 查审批记录、保存执行结果都用同一份账本。
        self.store = store

    # 按旧记录、限制、审批、执行和保存结果的顺序处理一次请求。
    def dispatch(self, call: dict[str, Any]) -> dict[str, Any]:
        # 这次调用的固定编号，恢复时用它判断是否已经执行过。
        invocation_id = call["invocation_id"]
        # 一次任务会有多次工具调用，它们共享任务编号。
        run_id = call["run_id"]
        # 用名字找到具体工具。
        name = call["name"]
        # 没有额外参数的工具也能接收一个空字典。
        args = call.get("args", {})

        # 先查执行记录，避免恢复时重复生成一份报告。
        effect = self.store.get_effect(invocation_id)
        # 找到记录说明至少曾经准备执行过。
        if effect is not None:
            # 检查原记录是否属于同一任务和工具，这里没有逐项比较参数。
            if effect["run_id"] != run_id or effect["tool_name"] != name:
                # 拒绝用别的任务或工具的编号冒领结果。
                raise ValueError("invocation_id 与原始工具调用不匹配")
            # 如果之前已有确定结果就不用再执行。
            if effect["status"] == "settled":
                # 直接交回旧结果，并标记这次复用了历史。
                return {"status": "completed", "result": effect["result"], "cached": True}
            # 只有执行意图或结果未知时先停下核对，不能推断写入没发生。
            return {"status": "reconciliation_required", "invocation_id": invocation_id}

        # 首次执行需要查宿主认可的工具定义。
        spec = self.registry.resolve(name)
        # 没有登记的名字不能直接调用任意代码。
        if spec is None:
            # 留下被拒绝的工具名和编号，便于排查错误步骤。
            self.store.record_event(run_id, "tool_denied", {
                "invocation_id": invocation_id,
                "tool": name,
                "reason": "tool_not_registered",
            })
            # 明确告诉工作流该工具没有注册。
            return {"status": "denied", "reason": "tool_not_registered"}

        # 某些工具会额外禁止特定参数。
        if spec.deny is not None:
            # 先把实际参数交给这条限制检查。
            reason = spec.deny(args)
            # 规则给出具体原因就不能再往下执行。
            if reason:
                # 把这次拒绝的依据写入历史。
                self.store.record_event(run_id, "tool_denied", {
                    "invocation_id": invocation_id,
                    "tool": name,
                    "reason": reason,
                })
                # 调用者可以根据原因解释为何没有执行。
                return {"status": "denied", "reason": reason}

        # 只有声明需要许可的写操作才进入这里。
        if spec.effect == "write" and spec.approval:
            # 取出绑定在本次调用编号上的决定。
            decision = self.store.get_decision(invocation_id)
            # 还没人作出选择时必须先暂停。
            if decision is None:
                # 记下等待批准的是哪一个操作。
                self.store.record_event(run_id, "tool_approval_required", {
                    "invocation_id": invocation_id,
                    "tool": name,
                    "effect": spec.effect,
                })
                # 告诉上层应当停在发布前，当前还没有写文件。
                return {"status": "approval_required", "invocation_id": invocation_id}
            # 已经明确拒绝的决定无需再次询问。
            if decision["grant"] == GRANT_REJECTED:
                # 把拒绝结果交给工作流结束任务。
                return {"status": "rejected", "invocation_id": invocation_id}
            # 比较实际许可和最低要求，防止权限不足仍继续。
            if _GRANT_RANK[decision["grant"]] < _GRANT_RANK[spec.approval]:
                # 需要用户重新提供符合要求的许可。
                return {"status": "approval_required", "invocation_id": invocation_id}
            # 较长时间有效的许可还要核对当初批准的配置。
            if decision["grant"] in {GRANT_SESSION, GRANT_PERMANENT}:
                # 若工具的权限相关配置改过，旧许可不一定合适。
                if decision["policy_digest"] != spec.digest():
                    # 重新请求审批，不沿用旧决定。
                    return {"status": "approval_required", "invocation_id": invocation_id}
            # 其余能通过上述检查的是一次性批准，需要记下已被使用。
            else:  # allowed-once
                # 一次性许可需要登记由哪次操作使用，第二次使用会失败。
                if not self.store.consume_decision(invocation_id, invocation_id):
                    # 这份许可已经用过，本次不能再写。
                    return {"status": "denied", "reason": "decision_already_consumed"}

        # 先留下准备执行的记录，即使接下来出错也知道这一步可能已发生。
        self.store.record_effect_intent(run_id, invocation_id, name)
        # 记录工具开始，方便从日志区分准备和实际调用。
        self.store.record_event(run_id, "tool_started", {
            "invocation_id": invocation_id,
            "tool": name,
            "effect": spec.effect,
        })

        # 下面的执行和保存结果都有可能失败。
        try:
            # 到这里才真正读数据或写报告。
            result = spec.handler(run_id, args)
            # 把结果记为已确认，日后重入时可复用。
            self.store.settle_effect(invocation_id, result)
        # 即使捕获到异常，报告也可能已经写入磁盘。
        except Exception as exc:
            # 把结果标为未知，阻止下一轮直接重做。
            self.store.mark_effect_unknown(invocation_id)
            # 把错误类型和说明记到这次任务的轨迹里。
            self.store.record_event(run_id, "tool_failed", {
                "invocation_id": invocation_id,
                "tool": name,
                "error": f"{type(exc).__name__}: {exc}",
            })
            # 上层需要知道哪一次操作还要人工查证。
            return {
                "status": "unknown",
                "invocation_id": invocation_id,
                "reason": f"{type(exc).__name__}: {exc}",
            }

        # 只有执行和保存结果都完成才记成功事件。
        self.store.record_event(run_id, "tool_completed", {
            "invocation_id": invocation_id,
            "tool": name,
        })
        # 标明本次是新取得的结果，区别于前面的历史复用。
        return {"status": "completed", "result": result, "cached": False}


# 为报告准备可以逐项核对的演示数据。
def lookup_business_context(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    """Return fictional local fixture data; this is not a real commerce connector."""
    # 销售额、流量和库存来自本地样例，并没有访问真实店铺。
    return {
        "source": "local-demo-fixture",
        "period": "本周对比上周",
        "sales": {"last_week": 100000, "this_week": 82000, "change_percent": -18},
        "traffic_change_percent": -3,
        "conversion_change_percent": -15,
        "refund_rate_change_points": 2,
        "inventory_note": "主推商品 A 曾缺货两天",
        "query": str(args.get("query", ""))[:500],
    }


# 本示例的发布只是在项目目录中保存一份 Markdown 文件。
def publish_report(run_id: str, args: dict[str, Any]) -> dict[str, Any]:
    """Write only to this demo's generated reports directory."""
    # 取得审批时已经准备好的那份正文。
    content = args.get("content")
    # 缺失、非文字或只有空白都无法构成报告。
    if not isinstance(content, str) or not content.strip():
        # 阻止产生一份空文件。
        raise ValueError("报告内容不能为空")
    # 限制单份报告的字符数。
    if len(content) > 20000:
        # 不静默截断用户已审阅的内容。
        raise ValueError("报告超过 20000 字符限制")

    # 首次发布时为报告准备目录。
    REPORT_ROOT.mkdir(parents=True, exist_ok=True)
    # 任务编号直接用于文件名，人工核对时可按编号查找。
    target = REPORT_ROOT / f"{run_id}.md"
    # 先写入旁边的临时文件，避免读到半份报告。
    temporary = target.with_suffix(".md.tmp")
    # 把草稿完整写入临时位置。
    temporary.write_text(content, encoding="utf-8")
    # 写完才切换为正式文件名。
    temporary.replace(target)
    # 交回保存结果、相对路径和长度，供验收与展示。
    return {
        "saved": True,
        "path": str(target.relative_to(PROJECT_ROOT)),
        "characters": len(content),
    }


# 宿主启动时集中登记这个实验需要的两项能力。
def register_demo_tools(registry: ToolRegistry) -> None:
    # 第一步取证只读本地样例，不请求写入许可。
    registry.register(ToolSpec(
        name="lookup_business_context",
        description="读取本地模拟销售数据，只读工具。",
        effect="read",
        handler=lookup_business_context,
    ))
    # 最后一步发布会改动磁盘，所以明确要求一次授权。
    registry.register(ToolSpec(
        name="publish_report",
        description="将分析报告写入 Demo 输出目录；写操作必须经过人工审批。",
        effect="write",
        # 单次授权只适用于当前调用，换一个任务不能拿来继续使用。
        approval=GRANT_ONCE,
        handler=publish_report,
    ))
