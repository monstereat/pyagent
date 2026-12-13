"""想看插件怎样拦住一次写入，先读 waterfall。只关心某件事发生过，用 emit 就够了。"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from inspect import isawaitable
from typing import Any

Observer = Callable[[Any], None]
WaterfallNext = Callable[[Any | None], Awaitable[Any]]
WaterfallHandler = Callable[[Any, WaterfallNext], Any]
Terminal = Callable[[Any], Any]


# 同一个事件可以有多个听众，区别在于他们能不能改变后续动作。
class EventBus:
    """emit / waterfall / parallel / serial / bail dispatch.

    - ``emit``: synchronous observers, cannot change the result.
    - ``waterfall``: ordered middleware; ``next_()`` delegates, returning early short-circuits.
    - ``parallel``: all handlers run concurrently and are awaited; results ignored.
    - ``serial``: handlers run in order, each receives the previous return value.
    - ``bail``: handlers run in order; the first non-None return wins and stops the chain.
    """

    def __init__(self) -> None:
        self._modes: dict[str, str] = {}
        self._observers: dict[str, list[Observer]] = defaultdict(list)
        self._waterfalls: dict[str, list[WaterfallHandler]] = defaultdict(list)
        self._parallels: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)
        self._serials: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)
        self._bails: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)

    # 给事件定好合作方式，避免有人只想旁听，另一个人却指望收到修改后的结果。
    def declare(self, event: str, mode: str) -> None:
        if mode not in {"emit", "waterfall", "parallel", "serial", "bail"}:
            raise ValueError(f"未知分发模式：{mode}")
        existing = self._modes.get(event)
        if existing is not None and existing != mode:
            raise ValueError(f"事件 {event} 已声明为 {existing}，不能改为 {mode}")
        self._modes[event] = mode

    # 没有特别约定时，按普通通知处理。
    def mode(self, event: str) -> str:
        return self._modes.get(event, "emit")

    # 每次登记都会交回一个取消方法，插件卸载时用它停止监听。
    def on(self, event: str, handler: Observer) -> Callable[[], None]:
        self.declare(event, "emit")
        self._observers[event].append(handler)

        def dispose() -> None:
            if handler in self._observers.get(event, []):
                self._observers[event].remove(handler)
        return dispose

    # 适合审批。每个处理者自己决定要不要把请求继续交下去。
    def onWaterfall(self, event: str, handler: WaterfallHandler) -> Callable[[], None]:
        self.declare(event, "waterfall")
        self._waterfalls[event].append(handler)

        def dispose() -> None:
            if handler in self._waterfalls.get(event, []):
                self._waterfalls[event].remove(handler)
        return dispose

    # 适合互不依赖的工作，例如同时记日志和统计次数。
    def onParallel(self, event: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        self.declare(event, "parallel")
        self._parallels[event].append(handler)

        def dispose() -> None:
            if handler in self._parallels.get(event, []):
                self._parallels[event].remove(handler)
        return dispose

    # 一个人的处理结果就是下一个人的输入。
    def onSerial(self, event: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        self.declare(event, "serial")
        self._serials[event].append(handler)

        def dispose() -> None:
            if handler in self._serials.get(event, []):
                self._serials[event].remove(handler)
        return dispose

    # 适合找第一个能回答问题的插件。
    def onBail(self, event: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        self.declare(event, "bail")
        self._bails[event].append(handler)

        def dispose() -> None:
            if handler in self._bails.get(event, []):
                self._bails[event].remove(handler)
        return dispose

    # 普通通知不会等待异步操作完成，这里的监听器必须同步处理。
    def emit(self, event: str, payload: Any) -> None:
        for handler in tuple(self._observers.get(event, [])):
            result = handler(payload)
            if isawaitable(result):
                raise TypeError("emit 监听器必须是同步函数；异步请使用 parallel")

    # 例如写报告时，审批插件可以直接回复“先等一下”，这样就不会走到写文件那一步。
    async def waterfall(
        self, event: str, payload: Any, terminal: Terminal | None = None
    ) -> Any:
        handlers = tuple(self._waterfalls.get(event, []))

        # 所有人都放行后，才会执行最终动作。
        async def finish(value: Any) -> Any:
            if terminal is None:
                return value
            result = terminal(value)
            return await result if isawaitable(result) else result

        # 每次只问一个插件，是否轮到下一个由它决定。
        async def dispatch(index: int, current: Any) -> Any:
            if index >= len(handlers):
                return await finish(current)

            # 调用 next_ 表示继续，也可以顺便把修改后的参数交过去。
            async def next_(replacement: Any | None = None) -> Any:
                next_value = current if replacement is None else replacement
                return await dispatch(index + 1, next_value)

            result = handlers[index](current, next_)
            return await result if isawaitable(result) else result

        return await dispatch(0, payload)

    # 各自拿到同一份输入，全部做完才返回。
    async def parallel(self, event: str, payload: Any) -> None:
        import asyncio
        handlers = tuple(self._parallels.get(event, []))

        async def run(handler: Callable[[Any], Any]) -> None:
            result = handler(payload)
            if isawaitable(result):
                await result

        await asyncio.gather(*(run(h) for h in handlers))

    # 后一个插件接着前一个的结果往下做。
    async def serial(self, event: str, payload: Any, initial: Any = None) -> Any:
        current = initial
        for handler in tuple(self._serials.get(event, [])):
            result = handler(payload) if current is None else handler(current)
            current = await result if isawaitable(result) else result
        return current

    # 只要有一个插件给出明确答复就停止，False 也算答复。
    async def bail(self, event: str, payload: Any) -> Any:
        for handler in tuple(self._bails.get(event, [])):
            result = handler(payload)
            value = await result if isawaitable(result) else result
            if value is not None:
                return value
        return None
