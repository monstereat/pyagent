---
name: pi-core
description: Explain the Pi Agent Loop, session tree, context assembly, compaction, tools and extensions. Use when a task asks to inspect or teach Pi's core harness architecture.
---

# Pi Core Architecture Skill

When explaining Pi, use these boundaries:

1. pi-ai owns provider/model abstraction, authentication resolution and streaming.
2. pi-agent-core owns the stateful Agent, Agent Loop, tool execution and lifecycle events.
3. pi-coding-agent composes the runtime with built-in coding tools, session storage, context loading, compaction, skills, extensions and CLI/TUI/RPC interfaces.
4. A session is an append-only tree. The active leaf selects the branch sent to the model.
5. Skills are advertised by metadata and loaded in full only when needed. Extensions are executable code loaded into the host process.
6. Pi intentionally keeps the default core small; it does not ship built-in plan mode or subagents.

Explain one request in this order:

User input
-> append to active session branch
-> assemble system prompt + active-branch context + tools
-> stream model response
-> append assistant message
-> execute tool calls and append tool results
-> continue while tool results or queued messages require another turn
-> finish the run and emit lifecycle events

Important boundaries:

- Do not describe this Python demo as the official Pi implementation or SDK.
- The demo uses the existing DeepSeek/LangChain adapter and only a small safe tool set.
- Pi extensions run with host process permissions. This demo restricts file tools to its own workspace and does not expose shell execution.
- Pi's pi-durable package is a separate experimental durable runtime; do not conflate it with the basic pi-agent-core loop.
