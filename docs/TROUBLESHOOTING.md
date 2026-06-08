# Troubleshooting

## No Models In The Selector

Run:

```bash
./scripts/doctor.sh --json
```

Check whether any model has `ready: true`.

## Codex Command Not Found

Check:

```bash
command -v codex
codex --version
```

If Codex is installed but not found, update `PATH` before starting the app.

## Codex Config Error

If you see:

```text
service_tier must be fast or flex
```

Edit `~/.codex/config.toml` and set:

```toml
service_tier = "fast"
```

## Claude Command Not Found

Check:

```bash
command -v claude
claude --version
```

If Claude Code is installed but not found, update `PATH`.

## API Model Missing Key

If doctor reports `missing OPENAI_API_KEY` or `missing ANTHROPIC_API_KEY`, edit `.env.local`.

Example:

```bash
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
```

Restart the web server after changing `.env.local`.

## API Smoke Test Fails

Run:

```bash
./scripts/doctor.sh --smoke --json
```

Common causes:

- Invalid API key
- Model name is not available to the account
- Provider endpoint is wrong
- Network cannot reach the provider
- Quota or billing is not enabled

## Stop Button On API Calls

CLI calls can be terminated immediately because the app owns the subprocess.

API calls cannot always be aborted after the HTTP request is in flight. The app records a stop request, restores the UI, and discards the API result when it returns.

