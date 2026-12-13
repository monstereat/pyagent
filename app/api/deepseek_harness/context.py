# 想知道为什么插件列表里的第一项最后才装好，可先看 PluginManager.mount 如何检查依赖。
"""Plugin context, service registration, reversible lifecycle and nested scopes.

Cordis teaching points covered here:

- ``inject``: plugins declare their dependencies declaratively; the manager
  mounts a plugin once all of them are available (readiness, not a hand-rolled
  topo sort of the whole list).
- ``Config``: a plugin may declare a typed config dataclass, instantiated once
  per mount and exposed as ``ctx.config``.
- nested scopes: ``Context.fork`` produces a child that shadows services without
  mutating the parent — the basis for per-agent capability isolation.
- every registration is reversible via ``ctx.effect`` and undone in reverse on
  dispose.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 描述卸载时要执行的函数和启动时要遍历的插件。
from collections.abc import Callable, Iterable
# Protocol 让不同插件遵守同一组安装约定，具体服务类型可以不同。
from typing import Any, Protocol

# 插件可以只接收通知，也可以参与决定下一步是否继续。
from .events import EventBus, Observer, WaterfallHandler

# 约定卸载操作无需额外参数，注册时就记住要清理什么。
Disposer = Callable[[], None]


# 一个可安装插件需要提供名字、依赖和安装入口。
class Plugin(Protocol):
    # 用名字在 Swagger 中识别安装了哪个插件。
    name: str
    # 列出启动前必须先有人提供的服务。
    inject: tuple[str, ...]

    # 依赖齐备后才执行这里约定的安装方法。
    def apply(self, ctx: "PluginContext") -> Any: ...


# 像按名字取服务的通讯录，本层没有就往父层找。
class Context:
    """Shared service container with a parent chain for scope isolation."""

    # 顶层独立运行，子层可以借用上层已经安装的服务。
    def __init__(self, parent: "Context | None" = None):
        # 保留向上查找的入口。
        self.parent = parent
        # 每层独立保存本层提供的对象。
        self.services: dict[str, Any] = {}
        # 子层沿用同一套事件通知，根层负责首次创建。
        self.events = parent.events if parent else EventBus()
        # 记录实际安装顺序，可能和传入顺序不同。
        self.plugin_names: list[str] = []

    # 只判断依赖是否就绪，暂时不取服务本身。
    def has(self, key: str) -> bool:
        # 当前层能找到时优先使用它。
        if key in self.services:
            # 已经满足这项依赖。
            return True
        # 本层缺少就继续向上找，直到根层为止。
        return self.parent.has(key) if self.parent else False

    # 按名称取得实际服务，例如负责模型调用的 llm。
    def get(self, key: str) -> Any:
        # 本层的同名实现可以覆盖继承来的版本。
        if key in self.services:
            # 直接把本层对象交给调用者。
            return self.services[key]
        # 本层没有才需要父层帮忙。
        if self.parent:
            # 按相同规则继续向上查询。
            return self.parent.get(key)
        # 所有层都没有提供时明确指出缺少哪个名字。
        raise KeyError(key)

    # 给单个 Agent 创建自己的服务范围，同时保留共享能力。
    def fork(self, overrides: dict[str, Any] | None = None) -> "Context":
        """Create a child scope that shadows the parent without mutating it."""
        # 新对象通过 parent 访问原服务，无需复制整套系统。
        child = Context(parent=self)
        # 有些任务需要临时换掉个别服务。
        if overrides:
            # 只修改子层，其他任务仍使用原版本。
            child.services.update(overrides)
        # 交回可以独立配置的新环境。
        return child

    # 用属性写法访问时会即时统计，无需额外调用方法。
    @property
    # 列出当前可用的全部服务名，包括继承的名字。
    def service_keys(self) -> list[str]:
        # 同名服务只展示一次。
        keys: set[str] = set()
        # 从离当前任务最近的这一层开始。
        ctx: Context | None = self
        # 沿父层一直找到根。
        while ctx is not None:
            # 收集这一层提供的名称。
            keys.update(ctx.services.keys())
            # 换到上一级继续查。
            ctx = ctx.parent
        # 按名字排序，便于在 Swagger 里对比。
        return sorted(keys)


# 每个插件都有自己的安装记录，卸载时只撤销它做过的事。
class PluginContext:
    """A plugin-scoped view that owns every registration it creates."""

    # 把插件和这次安装所在的环境关联起来。
    def __init__(self, parent: Context, plugin_name: str):
        # 共享服务和事件都从这里取得。
        self.parent = parent
        # 便于定位是哪一个插件创建的记录。
        self.plugin_name = plugin_name
        # 有 Config 的插件稍后会得到自己的配置实例。
        self.config: Any = None
        # 依次记下撤销注册、取消订阅等清理操作。
        self._disposers: list[Disposer] = []
        # 防止卸载后再注册资源或重复清理。
        self._disposed = False

    # 用属性让插件可以直接访问事件中心。
    @property
    # 插件与其他模块通过同一个事件中心沟通。
    def events(self) -> EventBus:
        # 取安装环境里的事件中心，避免插件各自发消息却互相听不到。
        return self.parent.events

    # 安装插件时按依赖名取得服务对象。
    def require(self, key: str) -> Any:
        # 使用上面同一套逐层查找规则。
        return self.parent.get(key)

    # 可选服务先问是否存在，避免直接获取时报错。
    def has_service(self, key: str) -> bool:
        # 把是否可用的判断交给安装环境。
        return self.parent.has(key)

    # 向其他插件提供一个可通过名称找到的服务。
    def provide(self, key: str, service: Any) -> None:
        # 同一层不能有两份同名实现。
        if key in self.parent.services:
            # 直接指出冲突，保护先安装的插件。
            raise RuntimeError(f"服务已注册，不能重复提供：{key}")
        # 从这一行起，后装的插件可以按名字使用它。
        self.parent.services[key] = service

        # 定义卸载时怎么撤回这个服务，暂时不执行。
        def remove_service() -> None:
            # 用 is 核对仍是当初提供的对象，避免误删别人的替代实现。
            if self.parent.services.get(key) is service:
                # 撤销这一次安装留下的服务名。
                self.parent.services.pop(key, None)

        # 把撤销函数交给插件保管，等卸载时再调用。
        self.effect(remove_service)

    # 插件创建的其他资源也能登记对应的清理步骤。
    def effect(self, disposer: Disposer) -> None:
        # 已经卸载的插件无法再保证日后有人清理。
        if self._disposed:
            # 拒绝继续登记，提醒调用方检查安装时机。
            raise RuntimeError("插件作用域已经释放")
        # 先记住清理方法，资源此时仍然可用。
        self._disposers.append(disposer)

    # 监听只需知道发生了什么的同步通知。
    def on(self, event: str, handler: Observer) -> None:
        # 订阅时同时保存退订方法，卸载后不再收到通知。
        self.effect(self.events.on(event, handler))

    # 加入可修改数据或提前终止的处理流程。
    def on_waterfall(self, event: str, handler: WaterfallHandler) -> None:
        # 例如卸载审批插件时也要移除它的前置检查。
        self.effect(self.events.on_waterfall(event, handler))

    # 注册可以与其他监听者一起等待的操作。
    def on_parallel(self, event: str, handler: Callable[[Any], Any]) -> None:
        # 保留单独移除这份并发监听的方法。
        self.effect(self.events.on_parallel(event, handler))

    # 注册需要按顺序传递处理结果的步骤。
    def on_serial(self, event: str, handler: Callable[[Any], Any]) -> None:
        # 让卸载流程知道如何从顺序处理列表中移除这一步。
        self.effect(self.events.on_serial(event, handler))

    # 注册可以给出首个明确答复的处理器。
    def on_bail(self, event: str, handler: Callable[[Any], Any]) -> None:
        # 卸载时移除这项候选答复。
        self.effect(self.events.on_bail(event, handler))

    # 撤回本插件安装期间登记过的资源。
    def dispose(self) -> None:
        # 可能在异常处理和正常关闭时都被调用。
        if self._disposed:
            # 第二次卸载直接结束。
            return
        # 先标记关闭，防止清理途中又注册新资源。
        self._disposed = True
        # 后登记的操作先撤销，避免提前移除它依赖的服务。
        for disposer in reversed(self._disposers):
            # 现在才真正调用先前保存的清理函数。
            disposer()
        # 释放对这些函数和关联对象的引用。
        self._disposers.clear()


# 按服务依赖决定插件启动顺序，遇到失败时统一撤销。
class PluginManager:
    """Mount plugins as soon as their declared dependencies are ready."""

    # 一个管理器负责一组共享服务的插件。
    def __init__(self, context: Context) -> None:
        # 后续插件都在这套环境里互相寻找。
        self.context = context
        # 只保留已经成功安装的插件环境。
        self._scopes: list[PluginContext] = []

    # 兼容两种声明所需服务的写法。
    def _inject(self, plugin: Plugin) -> tuple[str, ...]:
        # 优先看插件的 inject 清单。
        inject = getattr(plugin, "inject", None)
        # 没提供新写法才查看旧字段。
        if inject is None:
            # 两种写法都没有就可以直接启动。
            inject = getattr(plugin, "requires", ())
        # 固定本次读到的依赖列表。
        return tuple(inject)

    # 哪怕提供者排在后面，也先装依赖已满足的插件。
    def mount(self, plugins: Iterable[Plugin]) -> None:
        # 复制一份待安装清单，后续会逐个移除。
        pending = list(plugins)

        # 每轮都有机会用上上一轮新提供的服务。
        while pending:
            # 先假设本轮没有任何插件装好。
            progressed = False
            # 遍历副本，原清单删除元素时不会漏掉下一个插件。
            for plugin in tuple(pending):
                # 逐个核对必需服务，收集还找不到的名字。
                missing = [
                    key for key in self._inject(plugin)
                    if not self.context.has(key)
                ]
                # 缺依赖时先让其他插件尝试安装。
                if missing:
                    # 留在待办清单里等下一轮。
                    continue

                # 为这个插件单独记录服务和订阅，方便以后卸载。
                scope = PluginContext(self.context, plugin.name)
                # 查找插件是否定义了自己的配置类型。
                config_class = getattr(plugin, "Config", None)
                # 有配置就用默认参数创建，没有则留空。
                scope.config = config_class() if config_class is not None else None
                # 插件可能在安装了一部分服务后才报错。
                try:
                    # 调用实际安装代码，这时才会提供服务和订阅事件。
                    plugin.apply(scope)
                # 任何插件安装失败都要避免留下半套系统。
                except Exception:
                    # 先撤销当前未装完的插件。
                    scope.dispose()
                    # 再卸载早先已成功安装的部分。
                    self.dispose()
                    # 保留原错误供调用者排查。
                    raise

                # 成功后加入统一管理的卸载清单。
                self._scopes.append(scope)
                # 记录真实顺序，供 /plugins 展示。
                self.context.plugin_names.append(plugin.name)
                # 下轮无需再次安装这个插件。
                pending.remove(plugin)
                # 说明本轮有新进展，剩余插件可以再试。
                progressed = True

            # 一整轮都没装上，继续重复也不会有新服务出现。
            if not progressed:
                # 列出每个插件还在等谁，帮助定位相互等待的依赖。
                details = {
                    plugin.name: [
                        key for key in self._inject(plugin)
                        if not self.context.has(key)
                    ]
                    for plugin in pending
                }
                # 先清理本次装好的部分。
                self.dispose()
                # 报出具体缺失项，避免循环永远无法结束。
                raise RuntimeError(f"插件依赖无法满足，可能存在缺失或循环依赖：{details}")

    # 应用关闭或安装失败时统一释放整组插件。
    def dispose(self) -> None:
        # 最后安装的通常依赖先安装的，所以按相反顺序卸载。
        for scope in reversed(self._scopes):
            # 撤销当前插件创建的服务与订阅。
            scope.dispose()
        # 移除不再使用的插件环境引用。
        self._scopes.clear()
        # 让插件清单也反映当前已经卸载的状态。
        self.context.plugin_names.clear()
