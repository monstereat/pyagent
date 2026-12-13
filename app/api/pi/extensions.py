# 先看底部的具体扩展如何注册新工具，再看注册表如何把多个扩展交给运行器。
"""A tiny extension registry with lifecycle and tool-call hooks."""
# 把类型标注留到稍后解析，这样可以先引用后面才定义的类。
from __future__ import annotations

# Protocol 描述扩展要具备哪些方法，具体行为由各扩展自己编写。
from typing import Any, Protocol

# 用共同的消息类型表示用户、助手和工具发来的内容。
from langchain_core.messages import BaseMessage
# 让不同来源的工具可以放在同一份清单中。
from langchain_core.tools import BaseTool, tool


# 先看扩展能参与的五个时机，省略号表示这里只约定写法。
class PiExtension(Protocol):
    # 用可读名字标识扩展，出错时能找到来源。
    name: str

    # 装配时交出额外工具，例如查询当前扩展能力。
    def register_tools(self) -> list[BaseTool]: ...
    # 请求模型前可以补充这轮才需要的背景。
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]: ...
    # 运行中接收开始、结束等通知。
    async def on_event(self, event: dict[str, Any]) -> None: ...
    # 执行前可以返回拦截原因，返回 None 表示允许继续检查。
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None: ...
    # 工具返回后可以记录结果，也可以修改交给模型的内容。
    async def after_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        result: str,
        is_error: bool,
    ) -> str: ...


# 运行器只调用这一个对象，由它依次通知所有扩展。
class ExtensionRegistry:
    """Extensions are composed by the host and called at runtime hook points."""

    # 可以在创建时一次交入多项扩展。
    def __init__(self, extensions: list[PiExtension] | None = None):
        # 没有扩展时用空清单，后续遍历自然跳过。
        self.extensions = extensions or []

    # 支持在装配阶段再加一个扩展。
    def register(self, extension: PiExtension) -> None:
        # 追加顺序也决定后续检查的先后。
        self.extensions.append(extension)

    # 组合内置能力和各扩展额外提供的工具。
    def build_tools(self, builtins: list[BaseTool]) -> list[BaseTool]:
        # 复制原清单，避免影响调用者保存的内置工具。
        tools = list(builtins)
        # 先记住已经被占用的名字。
        names = {tool.name for tool in tools}
        # 按注册顺序询问每个扩展。
        for extension in self.extensions:
            # 一个扩展可以一次提供多个工具。
            for registered_tool in extension.register_tools():
                # 同名时模型无法分辨应该调用哪个函数。
                if registered_tool.name in names:
                    # 指出冲突来自哪个扩展和工具。
                    raise ValueError(f"Extension {extension.name} 注册了重复工具：{registered_tool.name}")
                # 新工具的名称也要参与下一次冲突检查。
                names.add(registered_tool.name)
                # 加入稍后要绑定给模型的清单。
                tools.append(registered_tool)
        # 运行器将按这份清单查找实际函数。
        return tools

    # 让每个扩展都有机会准备本轮模型输入。
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        # 先注册的扩展先调整。
        for extension in self.extensions:
            # 前一个扩展处理后的消息成为下一个扩展的输入。
            messages = await extension.augment_context(messages)
        # 最终版本只供这一次模型请求使用。
        return messages

    # 把同一件运行中发生的事通知给订阅者。
    async def emit(self, event: dict[str, Any]) -> None:
        # 每个扩展都可以独立记录这次事件。
        for extension in self.extensions:
            # 等当前扩展处理完再通知下一个。
            await extension.on_event(event)

    # 在工具真正产生影响前逐项检查。
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None:
        # 按顺序取得每个扩展的判断。
        for extension in self.extensions:
            # 让扩展根据工具名和参数决定是否阻止。
            reason = await extension.before_tool_call(name, args)
            # 有说明文字就代表该扩展不允许执行。
            if reason:
                # 遇到第一个拒绝就停，后面的扩展不能改成允许。
                return reason
        # 所有扩展都没反对，运行器才会查找实际工具。
        return None

    # 统一处理成功结果、被拦截的原因和执行错误。
    async def after_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        result: str,
        is_error: bool,
    ) -> str:
        # 每个扩展都能观察前一步的输出。
        for extension in self.extensions:
            # 用扩展交回的新内容继续传递，保留失败标记。
            result = await extension.after_tool_call(name, args, result, is_error)
        # 这是模型最后读到的工具结果。
        return result


# 用一个具体扩展示范新增工具、临时提示和写入检查。
class DemoAuditExtension:
    """Shows tool registration, transient context, and metadata-only auditing."""

    # 该名字也会出现在工具能力说明中。
    name = "demo-audit"

    # 为这一次运行单独准备审计记录。
    def __init__(self):
        # 这里只记事件名，完整事件由运行器保存。
        self.events: list[str] = []
        # 另记调用结果的长度和成败，便于与工具轨迹对照。
        self.tool_calls: list[dict[str, Any]] = []

    # 声明这个扩展额外提供的查询能力。
    def register_tools(self) -> list[BaseTool]:
        # 将下面的查询函数包装成模型可选工具。
        @tool
        # 模型想了解当前扩展时可以调用它。
        def inspect_pi_extension() -> str:
            """查询 Pi Demo 当前扩展的名称和能力。"""
            # 给出固定的能力说明，不需要再询问模型。
            return "demo-audit 提供工具注册、请求上下文提示、生命周期与工具调用审计。"

        # 注册表会把这项加入内置工具清单。
        return [inspect_pi_extension]

    # 每次模型请求前提醒它有这个新工具可用。
    async def augment_context(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        # 第一条是系统要求，星号收集后面所有历史消息。
        system, *history = messages
        # 复制系统消息并附加提示，避免每轮都改动原始提示。
        system = system.model_copy(update={
            "content": f"{system.content}\n\n"
            "当前启用了 demo-audit 扩展。用户询问扩展能力时，使用 inspect_pi_extension 查询。",
        })
        # 把新的第一条与原历史重新拼在一起。
        return [system, *history]

    # 审计只关心事件发生顺序。
    async def on_event(self, event: dict[str, Any]) -> None:
        # 提取事件名称，缺失时仍留下未知事件记录。
        self.events.append(str(event.get("type", "unknown")))

    # 演示扩展如何在工具真正执行前拒绝写入。
    async def before_tool_call(self, name: str, args: dict[str, Any]) -> str | None:
        # 只对写工具施加这项额外检查。
        if name == "write":
            # 缺路径按空串处理，下一步就会被拒绝。
            path = str(args.get("path", ""))
            # 只接受工作区下的文件名。
            if not path.startswith("workspace/"):
                # 运行器收到这段原因后会跳过写操作。
                return "写入路径不在 Demo workspace 中"
            # 即使在工作区里也要逐层检查受保护的名称。
            if any(part in path.split("/") for part in (".env", ".git", "node_modules")):
                # 说明拒绝原因，让模型重新选择目标。
                return "目标路径属于受保护目录"
        # 其他请求继续，文件工具还会自己检查真实路径。
        return None

    # 在工具结束后记录可供排查的信息。
    async def after_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        result: str,
        is_error: bool,
    ) -> str:
        # 只记名称、成败和长度，避免审计表重复保存文件全文。
        self.tool_calls.append({
            "name": name,
            "is_error": is_error,
            "result_length": len(result),
        })
        # 这次扩展只观察结果，模型收到的内容保持原样。
        return result
