"""先读 PluginManager.mount。比如负责审批的插件要等工具服务准备好才能工作。"""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, Protocol

from .events import EventBus, Observer, WaterfallHandler

Disposer = Callable[[], None]


# 插件声明自己要用哪些能力，再在 apply 里提供新能力。
class Plugin(Protocol):
    name: str
    inject: tuple[str, ...]

    def apply(self, ctx: "PluginContext") -> Any: ...


# 插件之间通过名字找服务。例如 agents 是路由请求的入口。
class Context:
    """Shared service container with a parent chain for scope isolation."""

    def __init__(self, parent: "Context | None" = None):
        self.parent = parent
        self.services: dict[str, Any] = {}
        self.events = parent.events if parent else EventBus()
        self.plugin_names: list[str] = []

    # 安装之前先确认所需服务是否已经有人提供。
    def has(self, key: str) -> bool:
        if key in self.services:
            return True
        return self.parent.has(key) if self.parent else False

    # 先找当前会话的配置，再往上找大家共用的配置。
    def get(self, key: str) -> Any:
        if key in self.services:
            return self.services[key]
        if self.parent:
            return self.parent.get(key)
        raise KeyError(key)

    # 新会话可以只改一两项设置，其余继续用公共服务。
    def fork(self, overrides: dict[str, Any] | None = None) -> "Context":
        """Create a child scope that shadows the parent without mutating it."""
        child = Context(parent=self)
        if overrides:
            child.services.update(overrides)
        return child

    # 把当前能找到的服务名列给 Swagger 看。
    @property
    def serviceKeys(self) -> list[str]:
        keys: set[str] = set()
        ctx: Context | None = self
        while ctx is not None:
            keys.update(ctx.services.keys())
            ctx = ctx.parent
        return sorted(keys)


# 插件安装时记下自己增加了哪些服务和监听器，卸载时才知道该撤掉什么。
class PluginContext:
    """A plugin-scoped view that owns every registration it creates."""

    def __init__(self, parent: Context, plugin_name: str):
        self.parent = parent
        self.plugin_name = plugin_name
        self.config: Any = None
        self._disposers: list[Disposer] = []
        self._disposed = False

    @property
    def events(self) -> EventBus:
        return self.parent.events

    # 依赖缺失时立刻报错，避免运行到一半才发现工具不存在。
    def require(self, key: str) -> Any:
        return self.parent.get(key)

    def hasService(self, key: str) -> bool:
        return self.parent.has(key)

    # 同一个名字只能由一个服务占用。卸载时还要确认它仍是自己安装的那个。
    def provide(self, key: str, service: Any) -> None:
        if key in self.parent.services:
            raise RuntimeError(f"服务已注册，不能重复提供：{key}")
        self.parent.services[key] = service

        def removeService() -> None:
            if self.parent.services.get(key) is service:
                self.parent.services.pop(key, None)

        self.effect(removeService)

    # 插件每占用一份资源，就记下对应的清理办法。
    def effect(self, disposer: Disposer) -> None:
        if self._disposed:
            raise RuntimeError("插件作用域已经释放")
        self._disposers.append(disposer)

    # 下面几种监听方式都会自动登记取消方法。区别见 events.py。
    def on(self, event: str, handler: Observer) -> None:
        self.effect(self.events.on(event, handler))

    def onWaterfall(self, event: str, handler: WaterfallHandler) -> None:
        self.effect(self.events.onWaterfall(event, handler))

    def onParallel(self, event: str, handler: Callable[[Any], Any]) -> None:
        self.effect(self.events.onParallel(event, handler))

    def onSerial(self, event: str, handler: Callable[[Any], Any]) -> None:
        self.effect(self.events.onSerial(event, handler))

    def onBail(self, event: str, handler: Callable[[Any], Any]) -> None:
        self.effect(self.events.onBail(event, handler))

    # 按安装的相反顺序撤销，先停掉使用服务的人，再撤掉服务。
    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for disposer in reversed(self._disposers):
            disposer()
        self._disposers.clear()


# 多个插件互相依赖时，让准备好的先装。
class PluginManager:
    """Mount plugins as soon as their declared dependencies are ready."""

    def __init__(self, context: Context) -> None:
        self.context = context
        self._scopes: list[PluginContext] = []

    # 新旧两种依赖声明最后都整理成服务名列表。
    def _inject(self, plugin: Plugin) -> tuple[str, ...]:
        inject = getattr(plugin, "inject", None)
        if inject is None:
            inject = getattr(plugin, "requires", ())
        return tuple(inject)

    # 例如审批插件排在工具插件前面，也能先跳过它，下一轮回来再装。
    def mount(self, plugins: Iterable[Plugin]) -> None:
        pending = list(plugins)

        while pending:
            progressed = False
            for plugin in tuple(pending):
                missing = [
                    key for key in self._inject(plugin)
                    if not self.context.has(key)
                ]
                if missing:
                    continue

                scope = PluginContext(self.context, plugin.name)
                config_class = getattr(plugin, "Config", None)
                scope.config = config_class() if config_class is not None else None
                try:
                    plugin.apply(scope)
                except Exception:
                    scope.dispose()
                    self.dispose()
                    raise

                self._scopes.append(scope)
                self.context.plugin_names.append(plugin.name)
                pending.remove(plugin)
                progressed = True

            # 完整走了一遍仍没有一个能装，继续等也没用。把缺少的服务名告诉开发者。
            if not progressed:
                details = {
                    plugin.name: [
                        key for key in self._inject(plugin)
                        if not self.context.has(key)
                    ]
                    for plugin in pending
                }
                self.dispose()
                raise RuntimeError(f"插件依赖无法满足，可能存在缺失或循环依赖：{details}")

    # 先卸载最后装上的插件，避免它清理时找不到依赖。
    def dispose(self) -> None:
        for scope in reversed(self._scopes):
            scope.dispose()
        self._scopes.clear()
        self.context.plugin_names.clear()
