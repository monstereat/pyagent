# 区分事件广播与可变换数据的异步工具流水线。
"""A small event bus with observer and waterfall extension points.

The async waterfall below is a teaching adaptation for Python tool execution.
It models ordered wrapping and short-circuiting, but is not Cordis API compatible.
"""

# 从 `collections` 导入 `defaultdict`。
from collections import defaultdict
# 从 `collections.abc` 导入 `Awaitable`、`Callable`。
from collections.abc import Awaitable, Callable
# 从 `inspect` 导入 `isawaitable`。
from inspect import isawaitable
# 从 `typing` 导入 `Any`。
from typing import Any

# 将从`Callable`取构造有序元组保存到 `Observer`。
Observer = Callable[[Any], None]
# 将从`Callable`取构造有序元组保存到 `WaterfallNext`。
WaterfallNext = Callable[[Any | None], Awaitable[Any]]
# 将从`Callable`取构造有序元组保存到 `WaterfallHandler`。
WaterfallHandler = Callable[[Any, WaterfallNext], Any]
# 将从`Callable`取构造有序元组保存到 `Terminal`。
Terminal = Callable[[Any], Any]


# 声明 `EventBus`，把相关状态和操作放在一起。
class EventBus:
    # 文档字符串，说明当前类或函数的职责。
    """Simplified Cordis-style event dispatch for the learning demo.

    emit() is a synchronous observation event.
    waterfall() is an async ordered middleware chain; a handler may call next_()
    to delegate, or return directly to short-circuit downstream handlers.
    """

    # 定义函数 `__init__`，接收依赖并初始化实例字段。
    def __init__(self) -> None:
        # 声明`self._observers`的类型，初始值由调用 `defaultdict`给出。
        self._observers: dict[str, list[Observer]] = defaultdict(list)
        # 声明`self._waterfalls`的类型，初始值由调用 `defaultdict`给出。
        self._waterfalls: dict[str, list[WaterfallHandler]] = defaultdict(list)

    # 定义函数 `on`。
    def on(self, event: str, handler: Observer) -> Callable[[], None]:
        # 把元素追加到列表或事件日志。
        self._observers[event].append(handler)

        # 定义函数 `dispose`。
        def dispose() -> None:
            # 将按键读取字典值，缺少该键时使用默认值保存到 `handlers`。
            handlers = self._observers.get(event, [])
            # 只有满足 `handler in handlers` 才进入此分支。
            if handler in handlers:
                # 调用 `remove`。
                handlers.remove(handler)

        # 向调用方返回`dispose`。
        return dispose

    # 定义函数 `on_waterfall`。
    def on_waterfall(
        # 声明参数`self`及其预期类型。
        self, event: str, handler: WaterfallHandler
    # 从`Callable`取构造有序元组。
    ) -> Callable[[], None]:
        # 把元素追加到列表或事件日志。
        self._waterfalls[event].append(handler)

        # 定义函数 `dispose`。
        def dispose() -> None:
            # 将按键读取字典值，缺少该键时使用默认值保存到 `handlers`。
            handlers = self._waterfalls.get(event, [])
            # 只有满足 `handler in handlers` 才进入此分支。
            if handler in handlers:
                # 调用 `remove`。
                handlers.remove(handler)

        # 向调用方返回`dispose`。
        return dispose

    # 定义函数 `emit`，把事件交给已注册的监听器。
    def emit(self, event: str, payload: Any) -> None:
        # 文档字符串，说明当前类或函数的职责。
        """Notify observers without allowing them to change the result."""
        # 遍历 `tuple(self._observers.get(event, []))`，当前元素赋给 `handler`。
        for handler in tuple(self._observers.get(event, [])):
            # 将调用 `handler`保存到 `result`。
            result = handler(payload)
            # 只有满足 `isawaitable(result)` 才进入此分支。
            if isawaitable(result):
                # 调用 `TypeError`。
                raise TypeError("emit 监听器必须是同步函数；异步拦截请使用 waterfall")

    # 定义异步函数 `waterfall`。
    async def waterfall(
        # 声明参数`self`及其预期类型。
        self, event: str, payload: Any, terminal: Terminal | None = None
    # `Any`。
    ) -> Any:
        # 文档字符串，说明当前类或函数的职责。
        """Run ordered wrappers around a terminal operation."""
        # 将调用 `tuple`保存到 `handlers`。
        handlers = tuple(self._waterfalls.get(event, []))

        # 定义异步函数 `finish`。
        async def finish(value: Any) -> Any:
            # 只有满足 `terminal is None` 才进入此分支。
            if terminal is None:
                # 向调用方返回值。
                return value
            # 将调用 `terminal`保存到 `result`。
            result = terminal(value)
            # 向调用方返回`await result if isawaitable(result) else result`。
            return await result if isawaitable(result) else result

        # 定义异步函数 `dispatch`。
        async def dispatch(index: int, current: Any) -> Any:
            # 拦截器都已执行后，调用流水线末端的实际操作。
            if index >= len(handlers):
                # 向调用方返回等待异步结果：调用 `finish`。
                return await finish(current)

            # 定义异步函数 `next_`。
            async def next_(replacement: Any | None = None) -> Any:
                # 拦截器可以替换流向下一环节的数据，省略替换值则保留当前载荷。
                next_value = current if replacement is None else replacement
                # 从下一个拦截器继续推进，实际工具在链条末端执行。
                return await dispatch(index + 1, next_value)

            # 把当前载荷和继续执行的函数交给拦截器，拦截器可以选择提前返回。
            result = handlers[index](current, next_)
            # 向调用方返回`await result if isawaitable(result) else result`。
            return await result if isawaitable(result) else result

        # 向调用方返回等待异步结果：调用 `dispatch`。
        return await dispatch(0, payload)
