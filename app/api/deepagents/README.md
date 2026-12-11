# DeepAgents 八二原则 Demo

这个示例把 DeepAgents 当作一个 Agent harness 来学：模型负责决策，middleware 给模型增加能力，backend 保存中间文件，`task` 把独立工作交给子 Agent。一次请求由 `create_deep_agent` 组装成 LangGraph 图，再由 `invoke` 运行。

## 核心机制

1. **规划**：`TodoListMiddleware` 提供 `write_todos`。0.7 版起它不再默认启用，所以这里显式添加。
2. **虚拟文件**：`StateBackend` 提供 `ls`、`read_file`、`write_file` 等工具，文件保存在本次图状态里。接口只返回文件路径，不把文件落到项目目录。每次请求重新建图，因此不会跨请求保留文件。
3. **委派**：两个子 Agent 分别负责概念研究和方案审查；主 Agent 通过 `task` 工具按描述选择。子 Agent 的内部消息不会完整出现在主 Agent 的 `tool_calls` 中。
4. **上下文管理**：`/summarization/run` 输入较长历史，并把摘要触发阈值降低至 300 token；检查 `/conversation_history/` 归档路径，验证确实触发压缩。正常用法仍使用模型适配的默认阈值。

5. **技能**：`assets/skills/explain-design/SKILL.md` 通过 `skills=` 注册，模型先看技能索引，需要时才读取正文。
6. **记忆**：`memory=` 加载 `/memory/AGENTS.md`。文件在 `.tmp/deepagents-demo/files/`，跨请求保留；只有明确要求才让 Agent 更新。
7. **权限与审批**：写 `/protected/**` 会被拒绝；写 `/notes/**` 会中断，`/advanced/resume` 用相同 `thread_id` 批准或拒绝后继续。演示接口没有用户身份校验，只适合本地学习。
8. **结构化输出**：`LessonResult` 通过 `ToolStrategy` 约束最终结果，返回 `summary` 和 `concepts`。
9. **持久化**：SQLite checkpointer 保存图状态，用于跨请求和进程重启后按 `thread_id` 继续；文件由 `FilesystemBackend` 落在 `.tmp/`。
10. **沙箱执行**：`/sandbox/run` 在临时 Docker 容器里执行命令，禁网络、只读根文件系统、无宿主挂载，并限制资源。每次执行是全新容器，不保存容器内文件。使用本机已有的 `postgres:16-alpine` 镜像。
11. **异步子 Agent**：`/async-subagent/run` 用 DeepAgents 的 `AsyncSubAgent` 配置调用已部署图；需要环境变量 `DEEPAGENTS_ASYNC_GRAPH_ID` 和 `DEEPAGENTS_ASYNC_URL`。当前项目没有部署远程图，因此未配置时返回 503。
12. **Rubric 自评**：`/rubric/run` 把验收标准作为 `rubric` 输入；独立 grader 返回 `needs_revision` 时，反馈进入主 Agent，直到 `satisfied` 或达到三轮上限。响应里的 `evaluations` 展示每轮判定。`RubricMiddleware` 从 `deepagents>=0.6.5` 可用，并非 0.7 独有。
13. **模型 Profile**：`/profile/run` 注册针对当前 DeepSeek 模型的 `HarnessProfile`，展示 `base_system_prompt`、`excluded_tools={"glob"}` 和 `tool_description_overrides`。Profile 注册表是进程级的，调用后同一进程中新建的同模型 Agent 也会受此配置影响。

`lookup_architecture` 是本地知识卡工具，不是联网检索。技能、记忆、审批和持久化示例集中在 `advanced.py`；沙箱与异步子 Agent 在 `extra.py`；验收、Profile 和摘要示例在 `quality.py`。

## 运行

启动项目后，在 Swagger UI 调用 `POST /api/v1/deepagents/run`。需要项目现有的 `DEEPSEEK_API_KEY` 配置。请求体可留空使用默认问题，也可以输入：

```json
{"query":"调用 task 委派 concept-researcher 分析规划；把结论写入 /notes/summary.md，再读回并总结。"}
```

响应中的 `tool_calls` 是主 Agent 可见工具轨迹；`todos` 是最终待办状态；`files` 是本次请求产生的虚拟文件路径。实际调用由模型决定，因此观察轨迹比只看最终回答更可靠。

进阶请求示例：

```json
{"query":"用 explain-design 技能解释架构，并将结论写到 /notes/summary.md"}
```

先调用 `POST /api/v1/deepagents/advanced/start`。若返回 `approval_required`，再调用 `POST /api/v1/deepagents/advanced/resume`，传入返回的 `thread_id` 与 `approve` 布尔值。`POST /api/v1/deepagents/sandbox/run` 可独立验证隔离执行。

验收示例调用 `POST /api/v1/deepagents/rubric/run`，可传入自己的 `query` 与 `rubric`。`/profile/run` 展示按模型装配，`/summarization/run` 展示长输入触发压缩。

## 自测问题

如果要让 `/notes/summary.md` 在下一次请求仍能读取，应该替换哪一层？为什么只复用同一个 Agent 对象还不够？
