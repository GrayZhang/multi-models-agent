# Agent Runtime Design

## 目标

把当前「多模型聊天框」升级成「本地多模型 Agent 工作台」，但不把项目改成大而全平台。

第一阶段的目标不是实现完整 MCP / Workflow / RAG 平台，而是先完成一个可控闭环：

1. Agent 可以像普通模型一样出现在模型下拉框。
2. Agent 能读当前会话、模型状态和项目文档。
3. Agent 可以调用白名单工具，并把过程流式展示给用户。
4. 高风险动作必须等待用户确认。
5. 所有工具调用、确认和结果都保存到会话历史，方便复盘和继续对话。

## 产品原则

- Agent 是「可选择的回复者」，不是后台自动流程。
- 用户仍然掌控每一轮由谁回答：Codex、Claude、API 模型，或某个 Agent。
- Agent 调用工具必须可见、可停止、可追踪。
- 网页本身不要让 Agent 模拟点击 DOM，而是暴露明确的语义化动作。
- 第一版只做本地可信工具，不接任意远程代码执行。

## 参考项目取舍

- LibreChat：参考它把 Agents、MCP、Artifacts、Code Interpreter 放进同一聊天体验的方向，但本项目只取「Agent 作为聊天 endpoint」和「工具过程可见」。
- Dify：参考 Agent + Workflow + Knowledge Pipeline 的分层，但第一阶段不做可视化编排。
- Open WebUI：参考工具调用、人类审批、Pipelines 的扩展思路，但本项目先保持轻量 Python 后端。
- LangGraph：参考 durable execution 和 human-in-the-loop，但第一阶段不引入图执行框架。
- CopilotKit / AG-UI：参考前端工具、后端工具、共享状态、审批流和事件协议，但先用现有 SSE 实现一个小协议。
- assistant-ui / tool-ui：参考工具调用卡片、审批卡片、进度卡片，不直接迁移 React。

## 概念模型

### Model

普通模型是一次性回复者：

```text
history + user message -> model -> assistant answer
```

当前 `cli` 和 `api` 类型都属于 Model。

### Agent

Agent 是带工具和运行状态的回复者：

```text
history + user message
  -> plan
  -> tool call
  -> tool result
  -> optional approval
  -> final answer
```

Agent 仍然在模型选择框里出现，但 `type = "agent"`。

### Tool

Tool 是后端或前端提供的白名单能力。每个工具必须声明：

- `id`
- `label`
- `description`
- `input_schema`
- `risk`
- `approval`
- `executor`

风险等级建议：

```text
read       只读，不需要确认
local      本地状态检查，默认可执行
quota      可能消耗 API / 模型额度，需要确认
write      写配置、写文件，需要确认
external   访问网络或第三方服务，需要确认
danger     shell 写操作、删除、推送等，第一阶段不开放
```

### Agent Event

Agent 执行过程通过 SSE 事件发给前端，不再只有 `delta`。

建议事件：

```json
{ "event": "agent_plan", "data": { "items": ["检查模型状态", "读取配置", "给出修复建议"] } }
{ "event": "tool_call", "data": { "id": "call_01", "tool": "models.status", "args": {} } }
{ "event": "tool_result", "data": { "id": "call_01", "summary": "Codex 在线，Claude 离线" } }
{ "event": "approval_required", "data": { "id": "approval_01", "tool": "doctor.smoke", "reason": "会真实消耗模型额度" } }
{ "event": "agent_message_delta", "data": { "content": "结论是..." } }
{ "event": "done", "data": { "session": {} } }
```

## 推荐配置格式

为了复用现有模型检测、模型下拉框和 `ModelConfig`，第一阶段建议仍然把 agent 写进 `config/models.local.toml`。

示例：

```toml
[models.local_dev_agent]
enabled = true
type = "agent"
label = "Agent · 本地开发助手"
base_model = "codex"
runtime = "native"
capabilities = ["text", "files", "file_read", "streaming"]
tools = [
  "app.get_state",
  "models.status",
  "doctor.basic",
  "project.search",
  "project.read",
  "chat.summarize"
]
approval_required = [
  "doctor.smoke",
  "config.write"
]
max_steps = 6
timeout = 900
```

后续如果 agent 配置变复杂，再拆成 `config/agents.local.toml`。

## 后端设计

### 模块拆分

建议新增：

```text
ai_debate/agent_runtime.py
ai_debate/agent_tools.py
```

职责：

- `agent_runtime.py`：Agent 主循环、事件流、暂停/恢复、最终回复组装。
- `agent_tools.py`：工具注册表、权限判断、工具执行、结果摘要。
- `model_registry.py`：扩展 `ModelConfig`，支持 `type = "agent"`、`base_model`、`approval_required`、`max_steps`。
- `web.py`：路由和 SSE 事件转发，不承载复杂 agent 逻辑。

当前实现已经包含一组受控本地开发工具：

- `fs.write` / `fs.patch`：只能写入项目目录内的非屏蔽路径，拒绝 `.git`、`chats`、`debates`、`logs`、`web_inputs`、`frontend/node_modules`、`frontend/dist` 等目录。
- `shell.run`：只允许白名单开发命令，例如 `./scripts/bootstrap.sh`、`./scripts/doctor.sh`、`npm run build`、`python3 -m py_compile ...`、只读 `git status/diff`；拒绝 `doctor.sh --smoke`、shell 操作符和破坏性命令。
- `web.start` / `web.check`：只针对 `localhost` / `127.0.0.1`，默认检查 `http://127.0.0.1:8787/api/health` 和 `/api/models/status`。
- `ai.delegate`：当 Agent 声明能力但当前本地工具不足时，自动委托具备对应能力的非 Agent 模型补位。

这些工具默认仍由用户手动选择 Agent 后触发，不把产品改回自动辩论流水线。

### 运行策略

当前 Agent 支持 `runtime_policy`，用于控制每一轮能不能读文件、写文件、打补丁、跑命令或启动服务。

```toml
runtime_policy = {
  mode = "auto",
  workspace_root = ".",
  sandbox_root = ".agent_sandbox",
  network_policy = "localhost",
  blocked_paths = [".env", ".env.local", ".git", ".agent_sandbox", "chats", "debates", "logs", "web_inputs", "config/models.local.toml"],
  command_allowlist = ["./scripts/doctor.sh", "./scripts/bootstrap.sh", "npm run build", "python3 -m py_compile", "git status", "git diff"],
  approval_required = ["doctor_smoke", "destructive_shell", "sensitive_paths"]
}
```

模式含义：

| Mode | 行为 |
| --- | --- |
| `read_only` | 只允许只读工具，例如模型状态、项目搜索、文件读取和 `web.check`。 |
| `sandbox` | 写文件、打补丁和运行命令会落在 `.agent_sandbox/worktrees/<chat_id>/` 的项目副本里；不允许 `web.start`。 |
| `project` | 允许直接改当前项目目录，但仍受保护路径、命令白名单和 localhost 限制。 |
| `auto` | 每轮按用户指令判断：解释/分析走只读，试一下走沙箱，直接改/修复/跑构建走项目目录。 |

前端有两层控制：

- Agent 设置页保存默认 `runtime_policy`，保存后下一轮生效。
- 聊天输入框上方提供“本轮权限”快捷切换；如果选择“跟随默认”，就使用 Agent 配置里的 `mode`。

后端会在工具执行入口再次校验策略，所以前端参数不能绕过保护路径或命令白名单。

### 调用入口

现有入口：

```python
run_model_cancellable(chat_id, config, prompt, output_path, task_dir, timeout, on_delta)
```

扩展为：

```python
if config.type == "agent":
    return run_agent_cancellable(..., on_event=on_event)
```

为了兼容现有模型流式输出，第一阶段可以让 `on_delta` 保留，同时新增 `on_event`：

```python
def run_agent_cancellable(..., on_event=None):
    emit("agent_plan", ...)
    emit("tool_call", ...)
    emit("tool_result", ...)
    emit("agent_message_delta", ...)
```

### Agent 主循环

第一阶段不依赖模型原生 tool calling，采用可解析标签协议：

```xml
<agent_plan>
["检查模型状态", "读取安装文档", "回答用户"]
</agent_plan>
<tool_call>
{"tool":"models.status","args":{}}
</tool_call>
```

循环逻辑：

1. 组装系统提示：包含会话历史、可用工具 manifest、输出协议。
2. 调用 `base_model`。
3. 如果返回 `<tool_call>`，校验工具、权限和参数。
4. 工具无需确认则执行，把结果写入 scratch context。
5. 工具需要确认则保存 interrupt，前端展示审批卡。
6. 到达 `<answer>` 或 `max_steps` 后结束。

建议第一阶段允许的工具：

| Tool | 风险 | 用途 |
| --- | --- | --- |
| `app.get_state` | read | 获取当前会话、当前选中模型、是否 running |
| `models.status` | read | 读取 `/api/models/status` 等价信息 |
| `doctor.basic` | local | 执行不消耗额度的 doctor 检测 |
| `doctor.smoke` | quota | 真实最小调用检测，必须确认 |
| `project.search` | read | 在项目内 `rg` 搜索 |
| `project.read` | read | 读取白名单项目文件 |
| `chat.summarize` | read | 汇总当前会话 |
| `config.write_model` | write | 写模型配置，必须确认 |

### 审批和恢复

会话新增状态：

```json
{
  "status": "awaiting_approval",
  "active_model": "local_dev_agent",
  "pending_approval": {
    "id": "approval_01",
    "tool": "doctor.smoke",
    "args": {},
    "reason": "会真实调用模型，可能消耗额度",
    "created_at": "..."
  }
}
```

新增接口：

```text
POST /api/chat/session/<id>/approval
```

请求：

```json
{ "approval_id": "approval_01", "decision": "approve" }
```

第一阶段可以采用简单策略：

- 遇到审批时结束本次 SSE，前端显示审批卡。
- 用户点击批准后，后端重新进入 agent loop，并把审批结果和之前 scratch context 带上。
- 用户拒绝后，agent 收到工具被拒绝的结果，继续生成替代方案。

## 前端设计

### 不让 Agent 点 DOM

网页给 Agent 的能力分两类：

1. 后端工具：状态检测、读文件、搜索、doctor。
2. 前端建议动作：切模型、打开设置、展示配置表单、导出会话。

前端建议动作不自动执行，先渲染成按钮：

```json
{
  "event": "ui_action",
  "data": {
    "label": "打开模型设置",
    "action": "open_model_settings",
    "args": {}
  }
}
```

用户点击后由浏览器调用现有 JS 函数。

### 消息结构

Assistant 消息新增 `agent_events`：

```json
{
  "role": "assistant",
  "model": "Agent · 本地开发助手",
  "content": "结论：Claude 未就绪...",
  "agent_events": [
    {"type": "agent_plan", "items": ["检查模型状态"]},
    {"type": "tool_call", "tool": "models.status"},
    {"type": "tool_result", "summary": "Codex 在线，Claude 离线"}
  ]
}
```

前端渲染：

- `agent_plan`：计划列表卡片
- `tool_call`：工具调用卡片
- `tool_result`：结果摘要卡片
- `approval_required`：审批卡片，包含「批准」「拒绝」
- `ui_action`：动作按钮

### 第一版 UI 位置

不新增复杂页面，直接在消息气泡内展示：

```text
Agent · 本地开发助手

[计划]
1. 检查模型状态
2. 读取安装文档
3. 给出修复建议

[工具] models.status
结果：Codex 在线，Claude 离线

结论正文...
```

后续再考虑右侧「工具事件抽屉」。

## 网页接入 Agent 的关键答案

网页本身接入 Agent，不应该理解为「Agent 控制网页按钮」，而应该理解为：

```text
网页暴露状态和动作
Agent 基于状态做计划
Agent 请求动作
用户批准动作
网页执行动作
执行结果回流给 Agent
```

这比 DOM 自动化更稳定，因为：

- 每个动作有明确权限。
- 每次执行都有审计记录。
- 前端改样式不会导致 Agent 失效。
- 高风险动作可以强制人工确认。

## 分阶段实现

### Phase 1：Agent 作为模型出现

范围：

- 扩展 `ModelConfig` 支持 `type = "agent"`。
- `models.local.toml` 支持 agent 配置。
- `/api/models/status` 能显示 agent ready。
- 模型下拉框出现 `Agent · 本地开发助手`。

验收：

- Agent 能出现在模型列表。
- Agent ready 取决于 `base_model` ready。

### Phase 2：Agent 事件流和工具卡片

范围：

- 新增 `agent_runtime.py` 和 `agent_tools.py`。
- SSE 支持 `agent_plan`、`tool_call`、`tool_result`、`agent_message_delta`。
- 前端消息内展示工具事件。

验收：

- 用户问「检查当前模型状态」。
- Agent 调用 `models.status`。
- 前端显示工具调用过程。
- 最后给出结论。

### Phase 3：审批流

范围：

- 支持 `approval_required`。
- 支持 `/api/chat/session/<id>/approval`。
- 前端展示批准 / 拒绝按钮。

验收：

- 用户让 Agent 跑真实检测。
- Agent 请求 `doctor.smoke`。
- 前端显示「会消耗额度，是否执行」。
- 用户批准后继续，拒绝后给替代方案。

### Phase 4：网页动作

范围：

- 支持 `ui_action`。
- 前端实现 `open_model_settings`、`select_model`、`create_chat`、`export_chat`。

验收：

- 用户说「帮我配置一个 OpenAI-compatible 模型」。
- Agent 展示配置建议和「打开模型设置」按钮。
- 用户点击后打开现有模型设置弹窗。

### Phase 5：项目知识库

范围：

- 索引 `README.md`、`AGENTS.md`、`docs/*.md`、配置模板。
- Agent 自动检索相关文档。

验收：

- 用户问部署问题，Agent 引用 `AGENTS.md` 和 `docs/INSTALL.md` 给出步骤。

## 第一阶段推荐任务拆分

建议先实现最小闭环：

1. 新增 agent 配置字段：`base_model`、`runtime`、`approval_required`、`max_steps`。
2. 新增内置 agent：`local_dev_agent`，默认 disabled，写到 `config/models.example.toml`。
3. `model_status()` 支持 agent：只检查 base model 是否 ready。
4. `run_model_cancellable()` 支持 agent，但第一版只调用 `models.status` 和 `project.search` 两个只读工具。
5. 前端先把 `agent_plan/tool_call/tool_result` 渲染成简单块。

这个版本做完后，产品就从「多模型聊天框」进入「可观察的 Agent 工作台」。

## 暂不做

- 不接任意 MCP server。
- 不开放 shell 写操作。
- 不让 Agent 自动修改 `.env.local`。
- 不做可视化 workflow 画布。
- 不引入 React / Next.js 重写前端。
- 不把隐藏思考链暴露出来。

## 主要风险

1. CLI 模型不一定稳定遵守标签协议。
   - 缓解：工具调用解析失败时退回普通回答。

2. Agent 循环可能跑太久。
   - 缓解：`max_steps` 默认 4-6，工具超时严格限制。

3. 用户误触消耗额度。
   - 缓解：`quota/write/external` 必须审批。

4. 工具输出太长污染上下文。
   - 缓解：工具结果保存原文到文件，只把摘要回填给模型。

5. 前端事件太多影响可读性。
   - 缓解：默认折叠工具详情，只显示摘要和状态。
