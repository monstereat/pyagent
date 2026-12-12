# 按服务依赖装配插件，并为挂载与卸载维护生命周期。
"""Plugin context, service registration and reversible plugin lifecycle."""

# 从 `collections.abc` 导入 `Callable`、`Iterable`。
from collections.abc import Callable, Iterable
# 从 `typing` 导入 `Any`、`Protocol`。
from typing import Any, Protocol

# 从 `.events` 导入 `EventBus`、`Observer`、`WaterfallHandler`。
from .events import EventBus, Observer, WaterfallHandler

# 将从`Callable`取构造有序元组保存到 `Disposer`。
Disposer = Callable[[], None]


# 声明 `Plugin`，约定实现者需要提供的接口。
class Plugin(Protocol):
    # 声明名称的类型。
    name: str
    # 声明`requires`的类型。
    requires: tuple[str, ...]

    # 定义函数 `apply`。
    def apply(self, ctx: "PluginContext") -> None: ...


# 声明 `Context`，把相关状态和操作放在一起。
class Context:
    # 文档字符串，说明当前类或函数的职责。
    """Shared service container owned by the running Harness."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self) -> None:
        # 声明`self.services`的类型，初始值由按下列键值组装字典给出。
        self.services: dict[str, Any] = {}
        # 将调用 `EventBus`保存到 `self.events`。
        self.events = EventBus()
        # 声明`self.plugin_names`的类型，初始值由构造列表给出。
        self.plugin_names: list[str] = []

    # 将此方法暴露为只读属性，通过属性访问触发计算。
    @property
    # 定义函数 `service_keys`。
    def service_keys(self) -> list[str]:
        # 向调用方返回返回排序后的新列表。
        return sorted(self.services)


# 声明 `PluginContext`，把相关状态和操作放在一起。
class PluginContext:
    # 文档字符串，说明当前类或函数的职责。
    """A plugin-scoped view that owns every registration it creates."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, parent: Context, plugin_name: str) -> None:
        # 将父级保存到 `self.parent`。
        self.parent = parent
        # 将插件名称保存到 `self.plugin_name`。
        self.plugin_name = plugin_name
        # 声明`self._disposers`的类型，初始值由构造列表给出。
        self._disposers: list[Disposer] = []
        # 将`False`保存到 `self._disposed`。
        self._disposed = False

    # 将此方法暴露为只读属性，通过属性访问触发计算。
    @property
    # 定义函数 `events`。
    def events(self) -> EventBus:
        # 向调用方返回`self`的父级的事件列表。
        return self.parent.events

    # 定义函数 `has_service`。
    def has_service(self, key: str) -> bool:
        # 向调用方返回`key in self.parent.services`。
        return key in self.parent.services

    # 定义函数 `require`，获取插件运行所需的已注册服务。
    def require(self, key: str) -> Any:
        # 只有满足 `key not in self.parent.services` 才进入此分支。
        if key not in self.parent.services:
            # 报告当前流程无法继续的原因。
            raise RuntimeError(f"插件 {self.plugin_name} 缺少服务依赖：{key}")
        # 向调用方返回从`self`的父级的`services`取键。
        return self.parent.services[key]

    # 定义函数 `provide`，将服务公开给依赖它的插件。
    def provide(self, key: str, service: Any) -> None:
        # 只有满足 `key in self.parent.services` 才进入此分支。
        if key in self.parent.services:
            # 报告当前流程无法继续的原因。
            raise RuntimeError(f"服务已注册，不能重复提供：{key}")
        # 将服务保存到 `self.parent.services[key]`。
        self.parent.services[key] = service

        # 定义函数 `remove_service`。
        def remove_service() -> None:
            # 只有满足 `self.parent.services.get(key) is service` 才进入此分支。
            if self.parent.services.get(key) is service:
                # 调用 `pop`。
                self.parent.services.pop(key, None)

        # 调用 `effect`。
        self.effect(remove_service)

    # 定义函数 `effect`。
    def effect(self, disposer: Disposer) -> None:
        # 文档字符串，说明当前类或函数的职责。
        """Register a cleanup function owned by this plugin."""
        # 只有满足 `self._disposed` 才进入此分支。
        if self._disposed:
            # 报告当前流程无法继续的原因。
            raise RuntimeError("插件作用域已经释放")
        # 把元素追加到列表或事件日志。
        self._disposers.append(disposer)

    # 定义函数 `on`。
    def on(self, event: str, handler: Observer) -> None:
        # 调用 `effect`。
        self.effect(self.events.on(event, handler))

    # 定义函数 `on_waterfall`。
    def on_waterfall(self, event: str, handler: WaterfallHandler) -> None:
        # 调用 `effect`。
        self.effect(self.events.on_waterfall(event, handler))

    # 定义函数 `dispose`。
    def dispose(self) -> None:
        # 只有满足 `self._disposed` 才进入此分支。
        if self._disposed:
            # 向调用方返回，结束当前函数。
            return
        # 将`True`保存到 `self._disposed`。
        self._disposed = True
        # 遍历 `reversed(self._disposers)`，当前元素赋给 `disposer`。
        for disposer in reversed(self._disposers):
            # 调用 `disposer`。
            disposer()
        # 调用 `clear`。
        self._disposers.clear()


# 声明 `PluginManager`，把相关状态和操作放在一起。
class PluginManager:
    # 文档字符串，说明当前类或函数的职责。
    """Mount plugins when their declared service dependencies are ready."""

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self, context: Context) -> None:
        # 将上下文保存到 `self.context`。
        self.context = context
        # 声明`self._scopes`的类型，初始值由构造列表给出。
        self._scopes: list[PluginContext] = []

    # 定义函数 `mount`，按服务依赖装配插件。
    def mount(self, plugins: Iterable[Plugin]) -> None:
        # 将待装配插件收集成列表，每完成一个便将它移出。
        pending = list(plugins)

        # 在 `pending` 成立时重复执行循环体。
        while pending:
            # 记录本轮是否有插件成功装配，用于识别无法满足的依赖。
            progressed = False
            # 遍历 `tuple(pending)`，当前元素赋给 `plugin`。
            for plugin in tuple(pending):
                # 将遍历来源并按表达式提取所需数据保存到 `missing`。
                missing = [
                    # 键。
                    key for key in plugin.requires
                    # 仅保留符合此条件的元素。
                    if key not in self.context.services
                # 结束当前参数列表或数据容器，回到外层表达式。
                ]
                # 此插件的服务依赖尚未注册，留到下一轮再尝试。
                if missing:
                    # 跳过循环余下的处理，继续下一项。
                    continue

                # 将调用 `PluginContext`保存到 `scope`。
                scope = PluginContext(self.context, plugin.name)
                # 尝试执行下方逻辑，发生异常时转交对应处理分支。
                try:
                    # 让插件在自己的作用域注册服务、监听器和清理回调。
                    plugin.apply(scope)
                # 捕获 `Exception`，按此分支处理。
                except Exception:
                    # 调用 `dispose`。
                    scope.dispose()
                    # 调用 `dispose`。
                    self.dispose()
                    # 把当前异常继续向上传递。
                    raise

                # 把元素追加到列表或事件日志。
                self._scopes.append(scope)
                # 把元素追加到列表或事件日志。
                self.context.plugin_names.append(plugin.name)
                # 调用 `remove`。
                pending.remove(plugin)
                # 将`True`保存到 `progressed`。
                progressed = True

            # 没有插件可继续装配时，收集缺失依赖并退出。
            if not progressed:
                # 将遍历来源并按表达式提取所需数据保存到 `details`。
                details = {
                    # 插件的名称。
                    plugin.name: [
                        # 键。
                        key for key in plugin.requires
                        # 仅保留符合此条件的元素。
                        if key not in self.context.services
                    # 结束当前参数列表或数据容器，回到外层表达式。
                    ]
                    # 为前面的推导表达式逐项提供输入。
                    for plugin in pending
                # 结束当前参数列表或数据容器，回到外层表达式。
                }
                # 调用 `dispose`。
                self.dispose()
                # 报告当前流程无法继续的原因。
                raise RuntimeError(f"插件依赖无法满足，可能存在缺失或循环依赖：{details}")

    # 定义函数 `dispose`。
    def dispose(self) -> None:
        # 按装配的逆序卸载插件，让依赖先于其提供者释放资源。
        for scope in reversed(self._scopes):
            # 调用 `dispose`。
            scope.dispose()
        # 调用 `clear`。
        self._scopes.clear()
        # 调用 `clear`。
        self.context.plugin_names.clear()
