# Install

## Requirements

- macOS or Linux
- Python 3.11+
- Optional: `codex` CLI
- Optional: `claude` CLI
- Optional: API keys for OpenAI, Anthropic, or OpenAI-compatible providers

## Bootstrap

```bash
git clone <repo-url>
cd codex-to-claude
./scripts/bootstrap.sh
```

The bootstrap script creates local ignored files:

- `.env.local`
- `config/models.local.toml`

## Check Models

Basic check:

```bash
./scripts/doctor.sh
```

Machine-readable check:

```bash
./scripts/doctor.sh --json
```

Real smoke test:

```bash
./scripts/doctor.sh --smoke
```

`--smoke` makes minimal real model calls. It can consume local CLI or API quota.

## Start

```bash
./scripts/start-web.sh
```

Open:

```text
http://127.0.0.1:8787
```

## Verify

```bash
curl -sS http://127.0.0.1:8787/api/health
curl -sS http://127.0.0.1:8787/api/models/status
```

At least one model should have:

```json
{
  "ready": true
}
```

