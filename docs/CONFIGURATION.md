# Configuration

The app loads models from two places:

1. Built-in local CLI models: Codex and Claude Code
2. Local API model config: `config/models.local.toml`

Secrets are loaded from `.env.local` and the process environment.

## Local CLI Models

Codex and Claude Code are built in. They appear in the UI when their CLI checks pass.

Codex model detection order:

1. `AI_DEBATE_CODEX_MODEL`
2. `~/.codex/config.toml` field `model`
3. Codex CLI default

Claude Code model detection order:

1. `AI_DEBATE_CLAUDE_MODEL`
2. `ANTHROPIC_MODEL`
3. `CLAUDE_MODEL`
4. Claude settings model
5. Built-in default `claude-opus-4-8`

## API Models

### Configure In The Web UI

Open `http://127.0.0.1:8787` and click `模型设置` in the top right.

1. Choose a provider
2. Fill model id, display name, model name, and API key
3. Click `保存并刷新`
4. The model appears in the chat selector when it is ready

The UI writes:

- `.env.local`
- `config/models.local.toml`

### Configure Manually

Copy the examples:

```bash
cp .env.example .env.local
cp config/models.example.toml config/models.local.toml
```

Edit `.env.local`:

```bash
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
```

Edit `config/models.local.toml` and enable the models you need:

```toml
[models.openai_gpt]
enabled = true
type = "api"
provider = "openai"
label = "OpenAI GPT"
model = "gpt-5.5"
api_key_env = "OPENAI_API_KEY"
capabilities = ["text"]
```

Run:

```bash
./scripts/doctor.sh
```

The model will appear in the chat selector when it is configured and ready.

## Supported Providers

- `openai`: OpenAI Responses API
- `anthropic`: Anthropic Messages API
- `openai-compatible`: chat-completions-compatible endpoint

## Local Files

Ignored local files:

- `.env.local`
- `config/models.local.toml`
- `chats/`
- `debates/`
- `web_inputs/`
- `logs/`
