# AGENTS.md

This project is a local multi-model chat app. It can call local Codex / Claude Code CLIs and configured API models from one browser UI.

## Goal

Deploy the app locally and confirm that at least one model is ready for chat.

## Required Steps

1. Run `./scripts/bootstrap.sh`
2. Run `./scripts/doctor.sh`
3. If API models are needed, edit `.env.local` and `config/models.local.toml`
4. Run `./scripts/doctor.sh --smoke` only after the user accepts that it will make real minimal model calls
5. Run `./scripts/start-web.sh`
6. Open `http://127.0.0.1:8787`

## Success Criteria

- `GET /api/health` returns `{"status":"ok"}`
- `GET /api/models/status` returns at least one model with `ready: true`
- The web UI loads at `http://127.0.0.1:8787`
- The model selector contains the ready models
- A user can send one message to a ready model and receive a reply

## Configuration Files

- `.env.local`: local secrets and model overrides. Never commit it.
- `config/models.local.toml`: local API model configuration. Never commit it.
- `config/models.example.toml`: committed template for API models.

## Do Not

- Do not commit `.env.local`
- Do not commit `config/models.local.toml`
- Do not delete `chats/`, `debates/`, `web_inputs/`, or `logs/` unless the user explicitly asks
- Do not expose the server on `0.0.0.0` by default
- Do not run `./scripts/doctor.sh --smoke` without considering that it can spend model/API quota
- Do not replace the user's `~/.codex` or `~/.claude` configuration

## Useful Commands

```bash
./scripts/bootstrap.sh
./scripts/doctor.sh
./scripts/doctor.sh --json
./scripts/start-web.sh
curl -sS http://127.0.0.1:8787/api/health
curl -sS http://127.0.0.1:8787/api/models/status
```

