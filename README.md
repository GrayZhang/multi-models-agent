# AI Debate Chat

本项目是一个本地多模型聊天工具。用户下载代码后，可以在自己的电脑上部署一个 ChatGPT 风格界面，把本机 Codex、Claude Code，以及配置好的 API 模型放到同一个聊天框里使用。

Web UI 采用手动聊天模式：发送前选择当前回复模型，每个模型都会拿到完整对话上下文。原来的自动审稿 CLI 仍然保留。

## Local Deploy

```bash
git clone <repo-url>
cd codex-to-claude
./scripts/bootstrap.sh
./scripts/doctor.sh
./scripts/start-web.sh
```

打开：

```text
http://127.0.0.1:8787
```

验收：

```bash
curl -sS http://127.0.0.1:8787/api/health
curl -sS http://127.0.0.1:8787/api/models/status
```

至少一个模型需要返回 `ready: true`。

## Model Checks

基础检测：

```bash
./scripts/doctor.sh
```

真实最小调用检测：

```bash
./scripts/doctor.sh --smoke
```

`--smoke` 会真实调用模型，可能消耗 CLI/API 额度。

检测维度包括：

- CLI 是否安装
- CLI 是否能运行
- 当前实际模型名
- API Key 是否配置
- 可选真实最小调用是否成功

## API Models

最简单的方式是在网页右上角点 `模型设置`：

1. 选择提供商
2. 填模型 ID、显示名称、模型名称和 API Key
3. 点 `保存并刷新`
4. 模型检测为在线后，会出现在聊天模型下拉框

也可以手动复制配置模板：

```bash
cp .env.example .env.local
cp config/models.example.toml config/models.local.toml
```

编辑 `.env.local`：

```bash
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
```

编辑 `config/models.local.toml`，把需要的模型 `enabled = true`。

支持：

- OpenAI Responses API
- Anthropic Messages API
- OpenAI-compatible chat completions API

## Agent Runtime

可以在 `config/models.local.toml` 里启用本地 Agent。Agent 会像普通模型一样出现在模型下拉框里，但它会先调用白名单工具，再基于工具结果回复。

第一版内置的是 native runtime，只开放只读工具：

- `app.get_state`
- `models.status`
- `project.search`
- `chat.summarize`

示例见 `config/models.example.toml` 里的 `models.local_dev_agent`。启用后，网页会显示 Agent 的计划、工具调用和工具结果卡片。

## Agent Deployment

给其他 agent 接手时，让它先读：

```text
AGENTS.md
docs/INSTALL.md
docs/CONFIGURATION.md
docs/TROUBLESHOOTING.md
docs/ARCHITECTURE.md
```

`AGENTS.md` 里已经写了部署步骤、成功标准和禁止事项。

## Web UI

Web UI 当前流程：

1. 在左侧创建或选择对话
2. 在右上角选择任意已就绪模型
3. 输入消息，也可以上传图片或文件后发送
4. 切换模型继续聊；后端会把完整历史传给当前模型

文本附件会截取内容进入模型上下文；图片会先用 macOS Vision OCR 提取文字，再把 OCR 结果、文件路径、类型和大小写入上下文；非文本文件会保存到会话目录，并把文件路径、类型和大小写入上下文。

模型回复会拆成“思路摘要”和“正式回复”。思路摘要是模型可公开的判断依据摘要，不展示隐藏 chain-of-thought。

界面里显示的是当前实际调用模型，不是 CLI 版本。配置好的 API 模型会自动出现在模型选择框里。

会话保存到 `chats/<日期-slug>/conversation.json`。

## Legacy Auto Workflow

CLI 仍支持旧的自动交叉审稿流程：

1. `claude` 严格审稿
2. `codex` 逐条回应并修订
3. `claude` 最终复核
4. `codex` 裁判综合
5. 生成 `final.md`

输出目录在 `debates/<日期-slug>/`。

## Continue Existing Task

如果中途失败或你之前用 `start` 创建了任务，可以继续自动跑：

```bash
./ai-debate auto debates/<task-dir>
```

## Manual Fallback

仍然保留手动中转。先创建任务：

```bash
./ai-debate start examples/technical_input.md --mode technical --rounds 1 --primary chatgpt --critic claude --judge codex
```

把生成的 `next-prompt.md` 发给对应模型。拿到回答后保存成 Markdown，再写回：

```bash
./ai-debate add debates/<task-dir> --file /path/to/answer.md
```

查看状态：

```bash
./ai-debate status debates/<task-dir>
```

生成最终报告：

```bash
./ai-debate synthesize debates/<task-dir>
```

## Workflow

如果 `input.md` 已经包含 `# 初稿`，流程从 Claude 审稿开始：

1. critic review
2. primary revision
3. critic final review
4. judge synthesis

如果没有初稿，流程会先生成 primary proposal prompt。
