# Architecture

## Overview

The app is a local web UI with a small Python HTTP server.

```text
web UI
  -> ai_debate.web
    -> ai_debate.model_registry
      -> local CLI models
      -> API models
```

## Main Modules

- `ai_debate/web.py`: HTTP server, chat sessions, attachments, model calls
- `ai_debate/model_registry.py`: model config loading, status checks, API provider calls
- `ai_debate/doctor.py`: command-line readiness checks
- `web/app.js`: browser UI and dynamic model selector
- `scripts/bootstrap.sh`: local setup
- `scripts/doctor.sh`: readiness check wrapper
- `scripts/start-web.sh`: start local web server

## Model Registry

The registry merges:

1. Built-in CLI models
2. `config/models.toml`
3. `config/models.local.toml`
4. `.env.local`
5. Process environment variables

`config/models.local.toml` and `.env.local` are ignored by git.

## Model Status

`GET /api/models/status` returns every enabled model with:

- `id`
- `label`
- `type`
- `provider`
- `ready`
- `status`
- `runtime_model`
- `detail`

The web UI uses this response to render the model selector and status pills.

## Chat Calls

Chat sends:

```text
POST /api/chat/session/<id>/message
```

The server:

1. Saves the user message
2. Builds a full-context prompt
3. Looks up the selected model id
4. Calls either a CLI subprocess or an API provider
5. Parses `<reasoning_summary>` and `<answer>`
6. Saves the assistant message

## Agent Runtime

Planned agent support is described in `docs/AGENT_RUNTIME_DESIGN.md`.

The intended direction is to keep agents inside the same model selector by adding
`type = "agent"` configs. An agent uses a ready base model plus a whitelist of
tools, streams visible tool events to the web UI, and asks for explicit approval
before quota-consuming or write actions.

## Attachments

Text files are embedded into the prompt as previews.

Images are OCR'd with macOS Vision through `scripts/ocr_image.swift`. If OCR fails, the model still receives file path and metadata.

## Local Data

Runtime data is stored locally:

- `chats/`
- `debates/`
- `web_inputs/`
- `logs/`

These directories are ignored by git.
