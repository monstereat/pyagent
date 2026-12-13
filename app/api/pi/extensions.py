# 以写笔记为例，扩展可以在写之前检查位置，在写之后记录结果。
"""想知道扩展到底能改什么，先读下面的 DemoAuditExtension，再回来看注册表什么时候调用它。"""
from __future__ import annotations  # 让后面定义的扩展类型也可以提前写进说明。

from typing import Any, Protocol  # Protocol 列出扩展需要提供哪些方法，具体实现可以各不相同。

from langchain_core.messages import BaseMessage  # 扩展可以接触本次准备发给模型的各种消息。
from langchain_core.tools import BaseTool, tool  # 扩展既能接收现成的工具，也能把自己的函数变成新工具。


# 扩展可以给模型新工具、补充提示、旁听事件，也可以在工具执行前后介入。
class PiExtension(Protocol):
    name: str  # 注册失败时靠这个名字找到出问题的扩展。

    # 例如给模型增加一个查询扩展能力的工具。
    def registerTools(self) -> list[BaseTool]: ...
    # 这一轮需要临时提醒模型什么？
    async def onContext(self, messages: list[BaseMessage]) -> list[BaseMessage]: ...
    # 只观察发生了什么，不改变结果。
    async def onEvent(self, event: dict[str, Any]) -> None: ...
    # 如果不让执行，就告诉调用方原因。
    async def onToolCall(self, name: str, args: dict[str, Any]) -> str | None: ...
    # 可以在交给模型之前处理工具的返回内容。
    async def onToolResult(
        self,  # 这次回调属于哪个扩展，就能使用它自己的记录。
        name: str,  # 告诉扩展执行的是读文件还是写文件。
        args: dict[str, Any],  # 例如写笔记时，参数里会带文件名和正文。
        result: str,  # 工具实际交回的文字，失败时也可能是错误原因。
        is_error: bool,  # 有了这个标记，扩展不用从文字里猜执行是否成功。
    ) -> str: ...  # 最终交回的文字会传给下一个扩展或模型。


# 同时安装多个扩展时，按注册顺序依次询问。
class ExtensionRunner:
    # 把扩展放在同一处管理，运行器只需要知道什么时候通知它们。
    """Extensions are composed by the host and called at runtime hook points."""

    # 每个运行器可以有自己的一组扩展。
    def __init__(self, extensions: list[PiExtension] | None = None):
        self.extensions = extensions or []  # 没装扩展时，内置工具仍然照常可用。

    # 新加入的扩展排在已有扩展后面。
    def register(self, extension: PiExtension) -> None:
        self.extensions.append(extension)  # 放到队尾，保留已有扩展的处理顺序。

    # 两个工具重名时，模型就没法指定要用哪一个，所以在启动时直接报错。
    def getActiveTools(self, builtins: list[BaseTool]) -> list[BaseTool]:
        tools = list(builtins)  # 先复制内置清单，避免给这次任务加工具时改到原来的清单。
        names = {tool.name for tool in tools}  # 记住已用的名字，防止扩展覆盖 read 之类的工具。
        for extension in self.extensions:  # 依次问每个扩展能提供哪些新能力。
            for registered_tool in extension.registerTools():  # 一个扩展也可以一次提供好几个工具。
                if registered_tool.name in names:  # 如果名字已被占用，就无法确定模型想调用哪一个。
                    # 把扩展名和冲突的工具名都报出来，方便修改。
                    raise ValueError(f"Extension {extension.name} 注册了重复工具：{registered_tool.name}")
                names.add(registered_tool.name)  # 后面的扩展也不能再用刚选好的名字。
                tools.append(registered_tool)  # 现在这个工具和内置工具一样可以供模型选择。
        return tools  # 返回完整清单，供运行器一边告诉模型，一边按名字查找函数。

    # 后一个扩展能看到前一个扩展刚补的内容。
    async def emitContext(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        for extension in self.extensions:  # 按安装的顺序请扩展检查本轮消息。
            messages = await extension.onContext(messages)  # 用上一位刚调整过的内容继续，避免前面的修改丢失。
        return messages  # 等所有扩展都看过后，再把这份消息发给模型。

    # 每个扩展都能听到同一件事，比如某个工具刚刚执行完。
    async def emit(self, event: dict[str, Any]) -> None:
        for extension in self.extensions:  # 例如一次工具调用开始了，所有扩展都能收到通知。
            await extension.onEvent(event)  # 等当前扩展记下这件事，再通知下一个。

    # 只要有一个扩展反对，就立即把理由交回运行器。
    async def emitToolCall(self, name: str, args: dict[str, Any]) -> str | None:
        for extension in self.extensions:  # 写文件前每个扩展都有机会检查。
            reason = await extension.onToolCall(name, args)  # 例如审核扩展会查看文件路径，发现不合适就给出理由。
            if reason:  # 只要有人提出了具体反对意见，就不再往下执行。
                return reason  # 把理由交给运行器，它会告诉模型这次为什么没写成。
        return None  # 所有检查都通过了，工具可以继续。

    # 例如第一个扩展先隐藏敏感信息，第二个扩展就只会看到处理后的结果。
    async def emitToolResult(
        self,  # 注册表负责把同一次调用的信息交给各个扩展。
        name: str,  # 用工具名字区分读、写和查询。
        args: dict[str, Any],  # 保留原来的输入，方便对照工具交回的内容。
        result: str,  # 第一个扩展看到的是工具的原始答复。
        is_error: bool,  # 工具失败时也要让扩展知道，方便留下记录。
    ) -> str:  # 处理过的文字随后会作为工具答复进入对话。
        for extension in self.extensions:  # 先执行最早注册的扩展。
            # 每个扩展都能接着处理前一个交回的文字。
            result = await extension.onToolResult(name, args, result, is_error)
        return result  # 最后一份结果才是模型会看到的版本。


# 这个例子同时演示两件事。它能增加查询工具，也能拦住不合适的写操作。
class DemoAuditExtension:
    # 例如问“当前扩展会做什么”，就可以观察扩展自己提供的工具。
    """Shows tool registration, transient context, and metadata-only auditing."""

    name = "demo-audit"  # 模型问起启用了哪些扩展时，可以用这个名字指认它。

    # 这两份记录最后会出现在 Swagger 的 extension_audit 里。
    def __init__(self):
        self.events: list[str] = []  # 记录本轮经历了哪些步骤，例如开始提问和结束回答。
        self.tool_calls: list[dict[str, Any]] = []  # 另存一份工具使用情况，方便只看文件有没有写成功。

    # 这个工具来自扩展，所以你在 tools.py 的内置清单里找不到它。
    def registerTools(self) -> list[BaseTool]:
        # 问模型“当前扩展能做什么”时，可以观察它有没有调用这里。
        @tool
        # 让模型自己查一下本次安装的扩展有哪些能力。
        def inspect_pi_extension() -> str:
            """查询 Pi Demo 当前扩展的名称和能力。"""  # 这句话会出现在模型能看到的工具说明里。
            return "demo-audit 提供工具注册、请求上下文提示、生命周期与工具调用审计。"  # 工具给模型一份本地说明，不用为这个问题访问网络。

        return [inspect_pi_extension]  # 注册表会把这个新工具和原来的读写工具放到一起。

    # 给本轮系统提示加一句使用说明，帮助模型发现刚注册的工具。
    async def onContext(self, messages: list[BaseMessage]) -> list[BaseMessage]:
        system, *history = messages  # 第一条是工作要求，后面才是之前聊过的话。
        system = system.model_copy(update={  # 只修改这次要用的副本，避免每次提问时重复追加说明。
            "content": f"{system.content}\n\n"  # 先保留原有要求，尤其是文件读写限制。
            "当前启用了 demo-audit 扩展。用户询问扩展能力时，使用 inspect_pi_extension 查询。",  # 再说明什么时候可以调用刚增加的查询工具。
        })
        return [system, *history]  # 把新说明放回开头，后面的对话顺序保持不变。

    # 这里只记事件名称，完整内容在运行器的 events 里。
    async def onEvent(self, event: dict[str, Any]) -> None:
        # 例如看到 turn_start 就知道又要问模型一轮了。
        self.events.append(str(event.get("type", "unknown")))

    # 先检查模型想写到哪里。路径不合要求时，文件工具根本不会启动。
    async def onToolCall(self, name: str, args: dict[str, Any]) -> str | None:
        if name == "write":  # 这个扩展只在写入前检查路径，读取另有工具自己的检查。
            path = str(args.get("path", ""))  # 从模型提交的参数里找它准备写入的位置。
            if not path.startswith("workspace/"):  # 练习笔记只能放在 workspace 里。
                return "写入路径不在 Demo workspace 中"  # 把允许的位置告诉模型，方便它换个路径重试。
            # 即使开头写对了，也不能往配置文件或依赖目录里写。
            if any(part in path.split("/") for part in (".env", ".git", "node_modules")):
                return "目标路径属于受保护目录"  # 把拒绝原因记下来，方便用户分清权限问题和文件故障。
        return None  # 没发现要拦下的情况，交给后续检查。

    # 即使写入被拒绝，也要记下这次尝试。返回原文，让模型知道发生了什么。
    async def onToolResult(
        self,  # 这份记录只属于当前扩展。
        name: str,  # 靠名字就能知道这次尝试做什么。
        args: dict[str, Any],  # 这里收到原始参数，但下面的记录不会复制整份笔记。
        result: str,  # 用结果的长度判断工具是否交回了内容。
        is_error: bool,  # 即使路径被拒绝，也要留下失败标记。
    ) -> str:  # 记录完毕后仍要把答复交回运行器。
        self.tool_calls.append({  # 每尝试一次工具就留一条记录。
            "name": name,  # 知道是哪个工具，才好去 tool_calls 找详细信息。
            "is_error": is_error,  # 失败的操作也会列出来，便于排查。
            "result_length": len(result),  # 只记有多少个字符，避免重复保存整篇正文。
        })
        return result  # 这个扩展只做记录，模型仍能读到原本的答复。
