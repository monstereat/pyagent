"""Plugin context, service registration and reversible plugin lifecycle."""

from collections.abc import Callable, Iterable
from typing import Any, Protocol

from .events import EventBus, Observer, WaterfallHandler

Disposer = Callable[[], None]


class Plugin(Protocol):
    name: str
    requires: tuple[str, ...]

    def apply(self, ctx: "PluginContext") -> None: ...


class Context:
    """Shared service container owned by the running Harness."""

    def __init__(self) -> None:
        self.services: dict[str, Any] = {}
        self.events = EventBus()
        self.plugin_names: list[str] = []

    @property
    def service_keys(self) -> list[str]:
        return sorted(self.services)


class PluginContext:
    """A plugin-scoped view that owns every registration it creates."""

    def __init__(self, parent: Context, plugin_name: str) -> None:
        self.parent = parent
        self.plugin_name = plugin_name
        self._disposers: list[Disposer] = []
        self._disposed = False

    @property
    def events(self) -> EventBus:
        return self.parent.events

    def has_service(self, key: str) -> bool:
        return key in self.parent.services

    def require(self, key: str) -> Any:
        if key not in self.parent.services:
            raise RuntimeError(f"插件 {self.plugin_name} 缺少服务依赖：{key}")
        return self.parent.services[key]

    def provide(self, key: str, service: Any) -> None:
        if key in self.parent.services:
            raise RuntimeError(f"服务已注册，不能重复提供：{key}")
        self.parent.services[key] = service

        def remove_service() -> None:
            if self.parent.services.get(key) is service:
                self.parent.services.pop(key, None)

        self.effect(remove_service)

    def effect(self, disposer: Disposer) -> None:
        """Register a cleanup function owned by this plugin."""
        if self._disposed:
            raise RuntimeError("插件作用域已经释放")
        self._disposers.append(disposer)

    def on(self, event: str, handler: Observer) -> None:
        self.effect(self.events.on(event, handler))

    def on_waterfall(self, event: str, handler: WaterfallHandler) -> None:
        self.effect(self.events.on_waterfall(event, handler))

    def dispose(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        for disposer in reversed(self._disposers):
            disposer()
        self._disposers.clear()


class PluginManager:
    """Mount plugins when their declared service dependencies are ready."""

    def __init__(self, context: Context) -> None:
        self.context = context
        self._scopes: list[PluginContext] = []

    def mount(self, plugins: Iterable[Plugin]) -> None:
        pending = list(plugins)

        while pending:
            progressed = False
            for plugin in tuple(pending):
                missing = [
                    key for key in plugin.requires
                    if key not in self.context.services
                ]
                if missing:
                    continue

                scope = PluginContext(self.context, plugin.name)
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

            if not progressed:
                details = {
                    plugin.name: [
                        key for key in plugin.requires
                        if key not in self.context.services
                    ]
                    for plugin in pending
                }
                self.dispose()
                raise RuntimeError(f"插件依赖无法满足，可能存在缺失或循环依赖：{details}")

    def dispose(self) -> None:
        for scope in reversed(self._scopes):
            scope.dispose()
        self._scopes.clear()
        self.context.plugin_names.clear()
