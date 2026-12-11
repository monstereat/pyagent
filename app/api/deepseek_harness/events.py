"""A small event bus with observer and waterfall extension points.

The async waterfall below is a teaching adaptation for Python tool execution.
It models ordered wrapping and short-circuiting, but is not Cordis API compatible.
"""

from collections import defaultdict
from collections.abc import Awaitable, Callable
from inspect import isawaitable
from typing import Any

Observer = Callable[[Any], None]
WaterfallNext = Callable[[Any | None], Awaitable[Any]]
WaterfallHandler = Callable[[Any, WaterfallNext], Any]
Terminal = Callable[[Any], Any]


class EventBus:
    """Simplified Cordis-style event dispatch for the learning demo.

    emit() is a synchronous observation event.
    waterfall() is an async ordered middleware chain; a handler may call next_()
    to delegate, or return directly to short-circuit downstream handlers.
    """

    def __init__(self) -> None:
        self._observers: dict[str, list[Observer]] = defaultdict(list)
        self._waterfalls: dict[str, list[WaterfallHandler]] = defaultdict(list)

    def on(self, event: str, handler: Observer) -> Callable[[], None]:
        self._observers[event].append(handler)

        def dispose() -> None:
            handlers = self._observers.get(event, [])
            if handler in handlers:
                handlers.remove(handler)

        return dispose

    def on_waterfall(
        self, event: str, handler: WaterfallHandler
    ) -> Callable[[], None]:
        self._waterfalls[event].append(handler)

        def dispose() -> None:
            handlers = self._waterfalls.get(event, [])
            if handler in handlers:
                handlers.remove(handler)

        return dispose

    def emit(self, event: str, payload: Any) -> None:
        """Notify observers without allowing them to change the result."""
        for handler in tuple(self._observers.get(event, [])):
            result = handler(payload)
            if isawaitable(result):
                raise TypeError("emit 监听器必须是同步函数；异步拦截请使用 waterfall")

    async def waterfall(
        self, event: str, payload: Any, terminal: Terminal | None = None
    ) -> Any:
        """Run ordered wrappers around a terminal operation."""
        handlers = tuple(self._waterfalls.get(event, []))

        async def finish(value: Any) -> Any:
            if terminal is None:
                return value
            result = terminal(value)
            return await result if isawaitable(result) else result

        async def dispatch(index: int, current: Any) -> Any:
            if index >= len(handlers):
                return await finish(current)

            async def next_(replacement: Any | None = None) -> Any:
                next_value = current if replacement is None else replacement
                return await dispatch(index + 1, next_value)

            result = handlers[index](current, next_)
            return await result if isawaitable(result) else result

        return await dispatch(0, payload)
