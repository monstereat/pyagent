# 先看底部的工具名单。模型只用知道读写工具名，实际存到哪里由传入的 backend 决定。
"""教学文件后端。工具负责消息协议，后端负责决定文件存放位置。"""

# 按大小写匹配文件名中的星号等通配符。
from fnmatch import fnmatchcase
# Path 访问磁盘，PurePosixPath 只整理虚拟路径。
from pathlib import Path, PurePosixPath
# 用正则识别 Windows 盘符，拒绝把它当虚拟路径。
import re
# 把可选值限制在列出的几个名称里，方便调用者选对模式。
from typing import Literal

# tool 公开读写能力，框架用 ToolRuntime 提供本轮文件和共享存储。
from langchain.tools import ToolRuntime, tool
# 用回执说明哪次读写成功或失败。
from langchain_core.messages import ToolMessage
# 让文件变化与工具回执一同写回执行图。
from langgraph.types import Command


# 让 notes/a 和 /notes/a 指向同一个虚拟文件。
def normalize_path(value: str, *, directory: bool = False) -> str:
    # 排除主目录缩写、盘符和不能用于文件名的空字符。
    if value.startswith('~') or re.match(r'^[a-zA-Z]:', value) or '\0' in value:
        # 避免把宿主机路径当作虚拟路径。
        raise ValueError('需要有效的虚拟文件路径')
    # 把反斜杠改成正斜杠，统一从虚拟根目录起算。
    path = PurePosixPath('/' + value.replace('\\', '/').lstrip('/'))
    # 根目录不能当文件读写，也不允许用两点跳到上级。
    if (path == PurePosixPath('/') and not directory) or '..' in path.parts:
        # 在触碰实际文件前报告错误。
        raise ValueError('需要有效的虚拟文件路径')
    # 所有后端都用同一种斜杠格式查找。
    return path.as_posix()


# 最轻量的实现，把路径和正文存在会话的 files 字段中。
class StateBackend:
    """文件由 LangGraph 状态持有，工具返回增量交给 reducer 合并。"""

    # 按路径取当前会话里的正文。
    def read(self, path, runtime):
        # 文件表尚未创建或路径不存在时返回 None。
        return runtime.state.get('files', {}).get(path)

    # 为列目录和搜索提供路径清单。
    def paths(self, runtime):
        # 只取字典的键，不复制全部正文。
        return list(runtime.state.get('files', {}))

    # 准备让执行图保存这次文件变化。
    def write(self, path, content, runtime):
        # 只交回改动的文件，外层会把它合入原文件表。
        return {'files': {path: content}}


# 需要重启后仍能访问时，把虚拟路径映射到本机磁盘。
class FilesystemBackend:
    """持久文件走数据目录，技能正文从项目资料目录只读加载。"""

    # 区分可写数据目录和随代码提供的教学资料。
    def __init__(self, root: Path, assets: Path):
        # 用户笔记和记忆保存在这里。
        self.root = root
        # 技能说明从这里读取。
        self.assets = assets

    # 找出虚拟路径实际对应的磁盘文件。
    def _target(self, path):
        # 技能走资料目录，其他文件走运行数据目录。
        root, relative = (self.assets, path.removeprefix('/skills/')) if path.startswith('/skills/') else (self.root, path.lstrip('/'))
        # 展开符号链接，确认最终访问的位置。
        target = (root / relative).resolve()
        # 检查最终位置是否还在刚选定的目录下。
        if not target.is_relative_to(root.resolve()):
            # 越界就停止，不能读取目录外的内容。
            raise ValueError('路径超出文件后端的范围')
        # 只有通过检查才把真实路径交给读写操作。
        return target

    # 读取一份保存在本地的文本。
    def read(self, path, runtime):
        # 先把虚拟路径换成已检查的磁盘路径。
        target = self._target(path)
        # 只给普通文件返回正文，不存在或是目录时返回 None。
        return target.read_text(encoding='utf-8') if target.is_file() else None

    # 把两个磁盘目录合并为模型看到的一份目录。
    def paths(self, runtime):
        # 收集虚拟名称，避免返回机器上的绝对路径。
        paths = []
        # 普通文件从根目录展示，技能资料另加技能前缀。
        for root, prefix in ((self.root, '/'), (self.assets, '/skills/')):
            # 逐个去掉宿主机目录部分，再加对应的虚拟前缀。
            paths.extend(prefix + p.relative_to(root).as_posix()
                         for p in root.rglob('*') if p.is_file() and not p.is_symlink())
        # 结果供 ls、glob 和 grep 共同使用。
        return paths

    # 路径规则固定，判断时无需访问具体实例。
    @staticmethod
    # 检查写入目标是否属于只读区域。
    def write_allowed(path):
        # 保留技能和受保护的资料，不让模型改写。
        return not path.startswith(('/skills/', '/protected/'))

    # 将本次内容直接写进本地文件。
    def write(self, path, content, runtime):
        # 先看该虚拟路径是否允许修改。
        if not self.write_allowed(path):
            # 拒绝时不创建目录也不碰原文件。
            raise ValueError('权限拒绝：该路径不允许写入')
        # 确认实际目标没有越出允许范围。
        target = self._target(path)
        # 如果解析后的目标和直接拼出的路径不同，可能绕过了原目录。
        if target != self.root.resolve() / path.lstrip('/'):
            # 拒绝沿符号链接写到别处。
            raise ValueError('写入路径不能经过符号链接')
        # 允许直接创建多层目录里的新文件。
        target.parent.mkdir(parents=True, exist_ok=True)
        # 同名文件的正文会被这次内容替换。
        target.write_text(content, encoding='utf-8')
        # 磁盘已完成写入，图状态无需再存一份正文。
        return {}


# 用共享存储的分区和路径定位文件，换线程也能访问。
class StoreBackend:
    """固定命名空间跨 thread_id 共享。图的 checkpointer 单独负责运行恢复。"""

    # 由调用方决定哪些任务共享一组文件。
    def __init__(self, namespace):
        # 后续读写都沿用这个分区。
        self.namespace = namespace

    # 按分区和文件名取一条存储记录。
    def read(self, path, runtime):
        # 实际存储对象由创建 Agent 时的 store 参数提供。
        item = runtime.store.get(self.namespace, path)
        # 从记录里取出正文，缺少记录时表示文件不存在。
        return item.value['content'] if item else None

    # 向共享存储查询当前分区内的路径。
    def paths(self, runtime):
        # 每条记录的键就是文件路径，结果受存储查询条数限制。
        return [item.key for item in runtime.store.search(self.namespace)]

    # 将文件交给跨会话共享的存储对象。
    def write(self, path, content, runtime):
        # 同一分区同一路径再次写入会更新内容。
        runtime.store.put(self.namespace, path, {'content': content})
        # 数据已交给 Store，无需写回当前会话的文件表。
        return {}


# 下面六个工具共用传进来的后端，换保存位置无需重写工具。
def file_tools(backend):
    # 先缩小搜索范围，避免每个工具都重复判断目录。
    def candidates(runtime, path):
        # 没有传搜索目录时从根目录开始。
        root = normalize_path(path or '/', directory=True)
        # 补上结尾斜杠，避免 /a 也匹配到 /abc。
        prefix = root.rstrip('/') + '/'
        # 同时保留完整和相对路径，前者读文件，后者匹配名称。
        return sorted((file, file.removeprefix(prefix)) for file in backend.paths(runtime)
                      if file == root or file.startswith(prefix))

    # 判断相对路径能否匹配用户的通配符。
    def matches(relative, pattern):
        # 逐层比较真实路径和搜索规则。
        def match_segments(parts, chunks):
            # 规则已经全部用完。
            if not chunks:
                # 路径也正好用完才算完全匹配。
                return not parts
            # 双星号可以代表任意层目录。
            if chunks[0] == '**':
                # 先假设 ** 匹配零层目录。如果失败，再向下一层非隐藏目录继续找。
                return match_segments(parts, chunks[1:]) or (
                    bool(parts) and not parts[0].startswith('.') and match_segments(parts[1:], chunks)
                )
            # 普通模式只匹配一层，隐藏名称需要明确写出开头的点。
            return bool(parts) and (not parts[0].startswith('.') or chunks[0].startswith('.')) and (
                fnmatchcase(parts[0], chunks[0]) and match_segments(parts[1:], chunks[1:])
            )

        # 按目录层级拆开，避免单个星号跨越斜杠。
        parts = relative.split('/')
        # 例如 *.md 只指定了文件名。
        if '/' not in pattern:
            # 忽略隐藏目录，在其他层级按最后一段文件名匹配。
            return not any(part.startswith('.') for part in parts[:-1]) and match_segments(parts[-1:], [pattern])
        # 包含目录时，从第一层开始依次比较。
        return match_segments(parts, pattern.lstrip('/').split('/'))

    # 让模型能收到具体错误，再决定是否换参数重试。
    def error(message, runtime):
        # 标记失败并带上原调用 ID，避免把错误当作文件正文。
        return ToolMessage(str(message), tool_call_id=runtime.tool_call_id, status='error')

    # 注册供模型浏览目录的工具。
    @tool
    # 只展示指定目录下一层的文件和子目录。
    def ls(path: str, runtime: ToolRuntime) -> list[str] | ToolMessage:
        """列出指定虚拟目录的直接子文件与子目录。"""
        # 路径有误时要给本次工具调用一个失败回执。
        try:
            # 列目录允许直接传根路径。
            root = normalize_path(path, directory=True)
            # 确保后面拼接文件名时只有一个斜杠。
            prefix = root.rstrip('/') + '/'
            # 只取最前面一段，子目录补斜杠，最后去重排序。
            return sorted({prefix + relative.split('/', 1)[0] + ('/' if '/' in relative else '')
                           for file, relative in candidates(runtime, root) if file != root})
        # 处理无法识别的虚拟目录。
        except ValueError as exc:
            # 把路径问题交还模型。
            return error(exc, runtime)

    # 注册按文件名查找的工具。
    @tool
    # 例如在笔记目录里找出所有 Markdown 文件。
    def glob(pattern: str, runtime: ToolRuntime, path: str | None = None) -> list[str] | ToolMessage:
        """用通配符筛选虚拟文件路径。"""
        # 搜索前需要验证起始目录。
        try:
            # 对相对路径应用规则，返回可直接用于读取的完整路径。
            return [file for file, relative in candidates(runtime, path) if matches(relative, pattern)]
        # 目录写错时无法正常搜索。
        except ValueError as exc:
            # 让模型看到原因后重新选择路径。
            return error(exc, runtime)

    # 注册按正文查找的工具。
    @tool
    # 支持返回文件名、匹配行或数量，便于按需控制输出长度。
    def grep(
        pattern: str, runtime: ToolRuntime, path: str | None = None, glob: str | None = None,
        output_mode: Literal['files_with_matches', 'content', 'count'] = 'files_with_matches',
        max_count: int | None = None,
    ) -> str | ToolMessage:
        """按字面文本匹配文件。可返回文件路径、匹配内容或每个文件的命中数。"""
        # 空关键词或非正数上限都不能用于本次查找。
        if not pattern or (max_count is not None and max_count < 1):
            # 提示模型修正查询条件。
            return error('搜索文本不能为空，max_count 必须大于 0', runtime)
        # 读不同后端时可能遇到路径或磁盘问题。
        try:
            # 所有文件共用一个匹配行预算，默认最多 100 行。
            remaining = max_count or 100
            # 按文件顺序收集展示用的文本。
            results = []
            # 先限定搜索目录，再逐个检查文件。
            for file, relative in candidates(runtime, path):
                # 若另指定了文件名规则，先过滤不匹配的路径。
                if glob and not matches(relative, glob):
                    # 跳过无关文件，省掉一次正文读取。
                    continue
                # 只读取通过文件名检查的文件。
                content = backend.read(file, runtime)
                # 从第 1 行开始记录行号和内容，只取剩余额度内的匹配项。
                hits = [(index, line) for index, line in enumerate((content or '').splitlines(), 1)
                        if pattern in line][:remaining]
                # 没有命中就不展示这个文件。
                if hits:
                    # 模型要求看具体句子时保留上下文位置。
                    if output_mode == 'content':
                        # 把路径和行号放在正文前，方便回到文件核对。
                        results.extend(f'{file}:{index}:{line}' for index, line in hits)
                    # 只需要概览时省略正文。
                    else:
                        # 按要求给出命中数量或单独的路径。
                        results.append(f'{file}:{len(hits)}' if output_mode == 'count' else file)
                    # 预算按命中行数扣减，即使只展示名称也一样。
                    remaining -= len(hits)
                    # 已经收集够了就无需继续读文件。
                    if remaining == 0:
                        # 提前结束文件遍历。
                        break
            # 每条结果独占一行，没找到时也明确说明。
            return '\n'.join(results) or 'No matches found'
        # 区分读取失败和确实没有命中。
        except (OSError, ValueError) as exc:
            # 通过工具回执说明具体失败原因。
            return error(exc, runtime)

    # 注册按行读取正文的工具。
    @tool
    # offset 决定跳过几行，limit 决定最多读几行。
    def read_file(file_path: str, runtime: ToolRuntime, offset: int = 0, limit: int = 1000) -> str | ToolMessage:
        """按行读取虚拟文件。offset 从 0 开始，输出行号从 1 开始。"""
        # 把路径和磁盘错误交还模型处理。
        try:
            # 先统一路径写法，避免同名文件找不到。
            path = normalize_path(file_path)
            # 从当前选定的后端取出正文。
            content = backend.read(path, runtime)
            # 空字符串仍是有效文件，只有 None 才表示缺失。
            if content is None:
                # 明确报告哪个文件不存在。
                return error(f"File '{path}' not found", runtime)
            # 负数按零处理，避免 Python 从文件末尾倒着取。
            offset, limit = max(0, offset), max(0, limit)
            # 例如 offset 为 2、limit 为 3，就取第 3 到 5 行。
            lines = content.splitlines()[offset:offset + limit]
            # 按最后一行的位数给行号留足空间。
            width = len(str(offset + len(lines)))
            # 展示原文件中的行号，翻页后不从 1 重新计数。
            return '\n'.join(f'{index:>{width}}  {line}' for index, line in enumerate(lines, offset + 1))[:12000]
        # 路径错误或读取失败时走这里。
        except (OSError, ValueError) as exc:
            # 保留具体失败原因供下一轮参考。
            return error(exc, runtime)

    # 新建、覆盖和局部替换最终都走同一套保存流程。
    def save(path, content, runtime):
        # 让具体后端决定写磁盘、写 Store 还是返回状态变化。
        update = backend.write(path, content, runtime)
        # 给发出请求的模型附上一条包含文件路径的成功回执。
        update['messages'] = [ToolMessage(f'Updated file {path}', tool_call_id=runtime.tool_call_id)]
        # 将需要保存的数据和回执一起交给图处理。
        return Command(update=update)

    # 注册整份写入工具。
    @tool
    # 用新正文替换整个文件，需要保留其他段落时应改用 edit_file。
    def write_file(file_path: str, content: str, runtime: ToolRuntime) -> ToolMessage | Command:
        """写入虚拟文件。如果文件已存在，替换完整内容。"""
        # 写入前后都可能遇到权限或路径错误。
        try:
            # 统一文件名，避免相同路径出现两份记录。
            path = normalize_path(file_path)
            # 保存完整正文并返回对应工具回执。
            return save(path, content, runtime)
        # 后端禁止写入或磁盘操作失败时在此处理。
        except (OSError, ValueError) as exc:
            # 告诉模型写入没成功。
            return error(exc, runtime)

    # 注册局部替换工具。
    @tool
    # 根据旧文本定位要改的片段，避免整篇重写。
    def edit_file(
        file_path: str, old_string: str, new_string: str, runtime: ToolRuntime, replace_all: bool = False,
    ) -> ToolMessage | Command:
        """替换文件中的匹配文本。默认只允许唯一匹配，replace_all 为真时替换全部。"""
        # 先验证目标和替换条件，通过后才保存。
        try:
            # 确定要编辑的唯一虚拟路径。
            path = normalize_path(file_path)
            # 先获取现有内容，未匹配的部分要原样保留。
            content = backend.read(path, runtime)
            # 统计旧片段出现几次，空片段或缺失文件按零次处理。
            count = content.count(old_string) if content is not None and old_string else 0
            # 找不到、替换前后相同或多处匹配但没明确要求全改时暂停。
            if not count or old_string == new_string or (count != 1 and not replace_all):
                # 告诉调用者应改用更精确的片段还是明确要求全替换。
                return error('需要已存在的文件与不同的新旧文本，多处匹配时须启用 replace_all', runtime)
            # Python 用 -1 表示全部替换，否则只改一处再保存。
            return save(path, content.replace(old_string, new_string, -1 if replace_all else 1), runtime)
        # 读取或保存途中出错时不能报告成功。
        except (OSError, ValueError) as exc:
            # 保留原调用编号，便于模型定位失败的编辑。
            return error(exc, runtime)

    # 装配 Agent 时把这六项一起提供给模型。
    return [ls, glob, grep, read_file, write_file, edit_file]

