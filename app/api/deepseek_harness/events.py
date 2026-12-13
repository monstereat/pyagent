# 观察者只收通知，审批处理器还可以阻止执行。看下半部分的分发方法了解两者为何不同。
"""A small event bus with Cordis-style dispatch modes.

Teaching point: every event has exactly one dispatch mode, so listeners know
whether they *observe* (emit), *wrap* (waterfall), *fan out* (parallel), *fold*
(serial), or *vote* (bail). The previous demo only taught emit + waterfall.
"""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# 第一次订阅某个事件时自动为它准备空列表。
from collections import defaultdict
# 区分立即给结果的函数和需要等待的操作。
from collections.abc import Awaitable, Callable
# 判断回调有没有返回需要等待的结果，兼容同步和异步写法。
from inspect import isawaitable
# 不同工具的参数和结果可能是文字、数字或对象，Any 表示这里不限定一种类型。
from typing import Any

# 观察者只接收通知，不用交回决策。
Observer = Callable[[Any], None]
# 处理器可以把修改后的数据交给下一步，并等待后续结果。
WaterfallNext = Callable[[Any | None], Awaitable[Any]]
# 每一步同时拿到当前数据和继续往下走的方法。
WaterfallHandler = Callable[[Any, WaterfallNext], Any]
# 所有检查都放行后，由最后这个函数执行实际操作。
Terminal = Callable[[Any], Any]


# 按事件名找到监听者，并按约定决定谁先运行、谁能叫停。
class EventBus:
    """emit / waterfall / parallel / serial / bail dispatch.

    - ``emit``: synchronous observers, cannot change the result.
    - ``waterfall``: ordered middleware; ``next_()`` delegates, returning early short-circuits.
    - ``parallel``: all handlers run concurrently and are awaited; results ignored.
    - ``serial``: handlers run in order, each receives the previous return value.
    - ``bail``: handlers run in order; the first non-None return wins and stops the chain.
    """

    # 每种通知方式各自保存监听名单。
    def __init__(self) -> None:
        # 记住每个事件约定的分发方式，避免以后混着用。
        self._modes: dict[str, str] = {}
        # 普通同步通知，例如记录某一步开始。
        self._observers: dict[str, list[Observer]] = defaultdict(list)
        # 可以在中途修改输入或直接拦截，例如人工审批。
        self._waterfalls: dict[str, list[WaterfallHandler]] = defaultdict(list)
        # 彼此独立的异步操作可以一起等待。
        self._parallels: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)
        # 后一步需要前一步结果时用这一组。
        self._serials: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)
        # 按顺序询问，谁先给出明确答案就停止。
        self._bails: dict[str, list[Callable[[Any], Any]]] = defaultdict(list)

    # 让同一个事件名始终遵守相同的处理约定。
    def declare(self, event: str, mode: str) -> None:
        # 只接受下面已经提供实现的五种方式。
        if mode not in {"emit", "waterfall", "parallel", "serial", "bail"}:
            # 拼错名称时在注册阶段就指出来。
            raise ValueError(f"未知分发模式：{mode}")
        # 检查以前有没有人用过这个事件名。
        existing = self._modes.get(event)
        # 不能让一方只发通知，另一方却期待能决定是否放行。
        if existing is not None and existing != mode:
            # 告诉插件原有约定和新写法冲突在哪里。
            raise ValueError(f"事件 {event} 已声明为 {existing}，不能改为 {mode}")
        # 保存约定供后面的监听者核对。
        self._modes[event] = mode

    # 查询当前事件按哪种方式处理。
    def mode(self, event: str) -> str:
        # 没有声明时先按普通通知理解。
        return self._modes.get(event, "emit")

    # 普通观察者只接收同步通知，例如记录步骤开始。
    def on(self, event: str, handler: Observer) -> Callable[[], None]:
        # 先确认这个事件名允许使用普通通知。
        self.declare(event, "emit")
        # 加入下次 emit 要通知的名单。
        self._observers[event].append(handler)

        # 把取消这一次订阅的步骤留给插件卸载时执行。
        def dispose() -> None:
            # 可能已经退订过，先确认它仍在名单里。
            if handler in self._observers.get(event, []):
                # 只移除这个函数，保留其他观察者。
                self._observers[event].remove(handler)
        # 把退订函数交回去，当前还要继续接收通知。
        return dispose

    # 允许处理器检查数据后放行、改写或提前返回。
    def on_waterfall(self, event: str, handler: WaterfallHandler) -> Callable[[], None]:
        # 约定此事件通过 next_ 逐步传递。
        self.declare(event, "waterfall")
        # 越早登记越先得到决定是否放行的机会。
        self._waterfalls[event].append(handler)

        # 为这一关准备单独的撤销方法。
        def dispose() -> None:
            # 只处理仍然有效的注册。
            if handler in self._waterfalls.get(event, []):
                # 下次请求会跳过这一关。
                self._waterfalls[event].remove(handler)
        # 由安装者决定什么时候移除检查。
        return dispose

    # 需要同时等待多个互不依赖的操作时选用这种订阅。
    def on_parallel(self, event: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        # 约定由 parallel 一起调度这组函数。
        self.declare(event, "parallel")
        # 把新任务加入并发通知名单。
        self._parallels[event].append(handler)

        # 插件停止后不再安排这项任务。
        def dispose() -> None:
            # 重复卸载时不再处理已移除的任务。
            if handler in self._parallels.get(event, []):
                # 下一次分发时只等待剩余任务。
                self._parallels[event].remove(handler)
        # 把取消订阅的方法留给插件。
        return dispose

    # 上一位的输出需要交给下一位时按顺序登记。
    def on_serial(self, event: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        # 规定后续使用 serial 逐个传递结果。
        self.declare(event, "serial")
        # 把新的加工步骤接到队尾。
        self._serials[event].append(handler)

        # 准备撤销这一步数据加工。
        def dispose() -> None:
            # 只移除仍在队列中的步骤。
            if handler in self._serials.get(event, []):
                # 其他步骤继续保持原来的相对顺序。
                self._serials[event].remove(handler)
        # 让调用者稍后可以移除这一环。
        return dispose

    # 适用于按顺序咨询，得到第一个答案就结束。
    def on_bail(self, event: str, handler: Callable[[Any], Any]) -> Callable[[], None]:
        # 约定由 bail 负责判断何时停止。
        self.declare(event, "bail")
        # 追加一个可以作答的候选函数。
        self._bails[event].append(handler)

        # 当提供答案的插件退出时撤回它的资格。
        def dispose() -> None:
            # 避免重复退订造成找不到元素的异常。
            if handler in self._bails.get(event, []):
                # 后面的候选者将有机会提前回答。
                self._bails[event].remove(handler)
        # 交回撤销函数，当前注册继续有效。
        return dispose

    # 立即逐个通知观察者，不收集返回值。
    def emit(self, event: str, payload: Any) -> None:
        # 先固定这一轮的名单，途中退订不会打乱遍历。
        for handler in tuple(self._observers.get(event, [])):
            # 把事件资料交给当前函数。
            result = handler(payload)
            # 同步通知没有等待异步任务的步骤。
            if isawaitable(result):
                # 提示改用支持异步等待的分发方式。
                raise TypeError("emit 监听器必须是同步函数；异步请使用 parallel")

    # 像逐关检查，处理器主动调用 next_ 才会走到下一关。
    async def waterfall(
        self, event: str, payload: Any, terminal: Terminal | None = None
    ) -> Any:
        # 固定本次请求经过的处理器顺序。
        handlers = tuple(self._waterfalls.get(event, []))

        # 全部放行后才来到最后一步。
        async def finish(value: Any) -> Any:
            # 有些调用只需要检查或改写数据。
            if terminal is None:
                # 没有最终动作就交回处理后的值。
                return value
            # 例如检查通过后在这里真正执行工具。
            result = terminal(value)
            # 最后一步既能是普通函数也能是异步函数。
            return await result if isawaitable(result) else result

        # index 表示轮到第几位，current 是它将收到的资料。
        async def dispatch(index: int, current: Any) -> Any:
            # 名单已经走完，说明没有更多检查。
            if index >= len(handlers):
                # 带着最后一版数据执行收尾动作。
                return await finish(current)

            # 把继续处理的权力交给当前函数，它也可以直接返回拒绝结果。
            async def next_(replacement: Any | None = None) -> Any:
                # 不传新值就沿用原资料，传值则交给下一步替换使用。
                next_value = current if replacement is None else replacement
                # 递进到下一位，等待后续处理的最终结果。
                return await dispatch(index + 1, next_value)

            # 把当前资料和继续方法交给这一位决定。
            result = handlers[index](current, next_)
            # 无论处理器同步返回还是异步等待，都把结果传回上一级。
            return await result if isawaitable(result) else result

        # 从第一位和最初的事件资料开始。
        return await dispatch(0, payload)

    # 所有监听者各自处理同一份输入，互相不依赖结果。
    async def parallel(self, event: str, payload: Any) -> None:
        # 用 gather 一起等待本轮的异步工作。
        import asyncio
        # 固定这次需要通知的人。
        handlers = tuple(self._parallels.get(event, []))

        # 把每个回调都包装成可等待的操作。
        async def run(handler: Callable[[Any], Any]) -> None:
            # 交给它原始资料，不使用其他回调的输出。
            result = handler(payload)
            # 普通函数此时已经执行完，异步函数还要等。
            if isawaitable(result):
                # 确保它完成后才结束这一项。
                await result

        # 等全部完成再返回，普通同步代码仍会占用当前线程。
        await asyncio.gather(*(run(h) for h in handlers))

    # 按顺序加工数据，前一步的结果会影响下一步。
    async def serial(self, event: str, payload: Any, initial: Any = None) -> Any:
        # 允许调用方指定第一步使用的起始值。
        current = initial
        # 按监听者注册顺序执行。
        for handler in tuple(self._serials.get(event, [])):
            # 没有前一步结果时使用最初的输入。
            result = handler(payload) if current is None else handler(current)
            # 等到本步完成才把新值交给下一步。
            current = await result if isawaitable(result) else result
        # 全部加工完成后返回最后的值。
        return current

    # 按顺序寻找第一个愿意给出明确结论的监听者。
    async def bail(self, event: str, payload: Any) -> Any:
        # 先注册的先有机会回答。
        for handler in tuple(self._bails.get(event, [])):
            # 每位看到的是同一个问题。
            result = handler(payload)
            # 等它明确答复后再判断是否继续。
            value = await result if isawaitable(result) else result
            # 只有 None 算没意见，False 也算明确答复。
            if value is not None:
                # 已经有答案，剩余监听者无需再问。
                return value
        # 没有人表态，留给调用者决定默认行为。
        return None
