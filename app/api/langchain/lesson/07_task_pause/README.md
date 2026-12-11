# 用户主动暂停任务 Demo

代码按职责拆分：`index.html` 只放页面结构，`style.css` 管视觉样式，`app.js` 管按钮、轮询和状态更新，`__init__.py` 管后台任务与 API。

先运行 `make dev`，再通过 `http://127.0.0.1:6660/api/v1/langchain/lesson/task-pause/demo` 打开页面；直接用 `file://` 打开 `index.html` 无法调用后端。在输入框写入任务，点击「开始新任务」，随后可以点输入框右下角或操作区的「暂停」。两个按钮调用同一个暂停接口。

## 执行机制

任务由后台线程模拟执行 8 个步骤，每步约 1.4 秒。`POST /start` 返回 `thread_id`；页面每 450 毫秒调用 `GET /status/{thread_id}` 更新进度。点击暂停后，`POST /pause/{thread_id}` 先将状态改为 `pause_requested`。当前步骤完成时，执行器保存进度并改为 `paused`。`POST /resume/{thread_id}` 从下一步继续。如果暂停请求尚未生效，继续操作会撤销该请求。

状态写入项目 `.tmp/task-pause-demo/` 中的 JSON 文件。页面把 `thread_id` 留在浏览器 `localStorage`，刷新后可重新获取状态。服务重启后，未完成的任务会显示为已暂停，可继续执行。已完成任务不能暂停或继续。

这个示例展示的是**协作式暂停**：正在运行的步骤不会被强行中断。它不调用 LLM，也不执行输入框里的任务文字；每一步只产生明确标记为「模拟执行」的事件。执行器是单进程本地演示，不适合直接用作多进程或分布式任务队列。
