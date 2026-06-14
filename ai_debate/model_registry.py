from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tomllib
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ai_debate.cli import PROJECT_ROOT, printable_command
from ai_debate.agent_policy import normalize_runtime_policy


DEFAULT_CLAUDE_MODEL = "claude-opus-4-8"
DEFAULT_ANTHROPIC_VERSION = "2023-06-01"
CONFIG_DIR = PROJECT_ROOT / "config"
LOCAL_MODELS_PATH = CONFIG_DIR / "models.local.toml"
LOCAL_ENV_PATH = PROJECT_ROOT / ".env.local"
LOCAL_ENV_FILES = [PROJECT_ROOT / ".env.local", PROJECT_ROOT / ".env"]
API_PROVIDERS = {"openai", "anthropic", "openai-compatible"}
STANDARD_CAPABILITIES = {
    "text": "文本",
    "vision": "图片",
    "files": "文件",
    "file_read": "文件读取",
    "web_search": "联网搜索",
    "web_fetch": "网页抓取",
    "streaming": "流式",
}


@dataclass
class ModelConfig:
    id: str
    label: str
    type: str
    enabled: bool = True
    provider: str = ""
    command: str = ""
    model: str = ""
    api_key_env: str = ""
    base_url: str = ""
    endpoint: str = ""
    max_tokens: int = 4096
    timeout: int = 120
    capabilities: list[str] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    base_model: str = ""
    runtime: str = ""
    approval_required: list[str] = field(default_factory=list)
    max_steps: int = 6
    runtime_policy: dict[str, Any] = field(default_factory=dict)
    source: str = "built-in"


def current_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def load_local_env() -> dict[str, str]:
    values: dict[str, str] = {}
    for path in LOCAL_ENV_FILES:
        if not path.exists():
            continue
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key:
                values[key] = value
    values.update(os.environ)
    return values


def clean_model_name(value: object) -> str:
    text = str(value or "").strip()
    return text if re.fullmatch(r"[A-Za-z0-9._:/\-\[\]]{2,160}", text) else ""


def built_in_models() -> dict[str, ModelConfig]:
    return {
        "codex": ModelConfig(
            id="codex",
            label="Codex",
            type="cli",
            command="codex",
            model="auto",
            capabilities=["text", "files", "file_read", "streaming"],
        ),
        "claude": ModelConfig(
            id="claude",
            label="Claude Code",
            type="cli",
            command="claude",
            model=DEFAULT_CLAUDE_MODEL,
            capabilities=["text", "files", "file_read", "web_search", "web_fetch", "streaming"],
            tools=["WebSearch", "WebFetch"],
        ),
    }


def load_config_files() -> list[tuple[Path, dict[str, Any]]]:
    configs = []
    for path in (CONFIG_DIR / "models.toml", CONFIG_DIR / "models.local.toml"):
        if not path.exists():
            continue
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        configs.append((path, data))
    return configs


def load_model_configs(include_disabled: bool = False) -> list[ModelConfig]:
    models = built_in_models()
    for path, data in load_config_files():
        raw_models = data.get("models", {})
        if not isinstance(raw_models, dict):
            continue
        for model_id, raw in raw_models.items():
            if not isinstance(raw, dict):
                continue
            model_id = str(model_id).strip()
            if not re.fullmatch(r"[A-Za-z0-9._-]{2,80}", model_id):
                continue
            base = models.get(model_id) or ModelConfig(
                id=model_id,
                label=model_id,
                type=str(raw.get("type") or "api"),
            )
            updates = dict(raw)
            config = ModelConfig(
                id=model_id,
                label=str(updates.get("label", base.label)),
                type=str(updates.get("type", base.type)),
                enabled=bool(updates.get("enabled", base.enabled)),
                provider=str(updates.get("provider", base.provider)),
                command=str(updates.get("command", base.command)),
                model=str(updates.get("model", base.model)),
                api_key_env=str(updates.get("api_key_env", base.api_key_env)),
                base_url=str(updates.get("base_url", base.base_url)),
                endpoint=str(updates.get("endpoint", base.endpoint)),
                max_tokens=int(updates.get("max_tokens", base.max_tokens) or base.max_tokens),
                timeout=int(updates.get("timeout", base.timeout) or base.timeout),
                capabilities=normalize_capabilities(updates.get("capabilities", base.capabilities)),
                tools=list(updates.get("tools", base.tools) or []),
                base_model=str(updates.get("base_model", base.base_model)),
                runtime=str(updates.get("runtime", base.runtime)),
                approval_required=list(updates.get("approval_required", base.approval_required) or []),
                max_steps=int(updates.get("max_steps", base.max_steps) or base.max_steps),
                runtime_policy=normalize_runtime_policy(updates.get("runtime_policy", base.runtime_policy)),
                source=config_source_label(path),
            )
            models[model_id] = config
    result = list(models.values())
    if not include_disabled:
        result = [item for item in result if item.enabled]
    return result


def config_source_label(path: Path) -> str:
    try:
        return str(path.relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def get_model_config(model_id: str) -> ModelConfig | None:
    for config in load_model_configs(include_disabled=False):
        if config.id == model_id:
            return config
    return None


def codex_config_model() -> str:
    config_path = Path.home() / ".codex" / "config.toml"
    if not config_path.exists():
        return ""
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError:
        return ""
    return clean_model_name(config.get("model"))


def codex_config_problem() -> str:
    config_path = Path.home() / ".codex" / "config.toml"
    if not config_path.exists():
        return ""
    try:
        config = tomllib.loads(config_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        return f"config.toml parse failed: {exc}"

    service_tier = config.get("service_tier")
    if service_tier and service_tier not in {"fast", "flex"}:
        return f"config.toml service_tier must be fast or flex, got {service_tier}"
    return ""


def json_settings_model(path: Path) -> str:
    if not path.exists():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return ""
    if not isinstance(data, dict):
        return ""
    model_name = clean_model_name(data.get("model"))
    if model_name:
        return model_name
    env = data.get("env")
    if isinstance(env, dict):
        for key in ("AI_DEBATE_CLAUDE_MODEL", "ANTHROPIC_MODEL", "CLAUDE_MODEL"):
            model_name = clean_model_name(env.get(key))
            if model_name:
                return model_name
    return ""


def claude_settings_model() -> str:
    for path in (
        PROJECT_ROOT / ".claude" / "settings.local.json",
        PROJECT_ROOT / ".claude" / "settings.json",
        Path.home() / ".claude" / "settings.json",
    ):
        model_name = json_settings_model(path)
        if model_name:
            return model_name
    return ""


def runtime_model_for_config(config: ModelConfig, env: dict[str, str] | None = None) -> tuple[str, str]:
    env = env or load_local_env()
    if config.type == "agent":
        return clean_model_name(config.base_model) or config.base_model, config.source
    if config.type == "api":
        return clean_model_name(config.model), config.source

    configured = clean_model_name(config.model)
    if configured and configured != "auto":
        return configured, config.source

    if config.command == "codex":
        env_model = clean_model_name(env.get("AI_DEBATE_CODEX_MODEL"))
        if env_model:
            return env_model, "AI_DEBATE_CODEX_MODEL"
        config_model = codex_config_model()
        if config_model:
            return config_model, "~/.codex/config.toml"
        return "", "codex cli default"

    if config.command == "claude":
        for env_name in ("AI_DEBATE_CLAUDE_MODEL", "ANTHROPIC_MODEL", "CLAUDE_MODEL"):
            env_model = clean_model_name(env.get(env_name))
            if env_model:
                return env_model, env_name
        settings_model = claude_settings_model()
        if settings_model:
            return settings_model, "claude settings"
        return DEFAULT_CLAUDE_MODEL, "built-in default"

    return configured, config.source


def cli_version(command: str) -> dict[str, Any]:
    try:
        result = subprocess.run(
            [command, "--version"],
            text=True,
            capture_output=True,
            timeout=8,
            cwd=PROJECT_ROOT,
        )
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except OSError as exc:
        return {"error": str(exc)}

    output = (result.stdout or result.stderr or "").strip().splitlines()
    return {
        "returncode": result.returncode,
        "display": output[0] if output else f"exit code {result.returncode}",
    }


def model_status(config: ModelConfig, smoke: bool = False) -> dict[str, Any]:
    env = load_local_env()
    status = base_status(config)
    if not config.enabled:
        status.update({"online": False, "ready": False, "status": "disabled", "detail": "disabled"})
        return status

    if config.type == "cli":
        status.update(cli_model_status(config, env, smoke))
        return status

    if config.type == "api":
        status.update(api_model_status(config, env, smoke))
        return status

    if config.type == "agent":
        status.update(agent_model_status(config, smoke))
        return status

    status.update({"online": False, "ready": False, "status": "offline", "detail": f"unknown type: {config.type}"})
    return status


def base_status(config: ModelConfig) -> dict[str, Any]:
    runtime_model, runtime_model_source = runtime_model_for_config(config)
    capabilities = normalize_capabilities(config.capabilities)
    return {
        "id": config.id,
        "model": config.id,
        "label": config.label,
        "type": config.type,
        "provider": config.provider,
        "enabled": config.enabled,
        "configured": True,
        "online": False,
        "ready": False,
        "status": "checking",
        "detail": "",
        "runtime_model": runtime_model,
        "runtime_model_source": runtime_model_source,
        "capabilities": capabilities,
        "capability_labels": [STANDARD_CAPABILITIES[item] for item in capabilities],
        "tools": config.tools,
        "base_model": config.base_model,
        "runtime": config.runtime,
        "approval_required": config.approval_required,
        "max_steps": config.max_steps,
        "runtime_policy": normalize_runtime_policy(config.runtime_policy),
        "source": config.source,
        "checked_at": current_iso(),
    }


def cli_model_status(config: ModelConfig, env: dict[str, str], smoke: bool) -> dict[str, Any]:
    command = config.command or config.id
    binary_path = shutil.which(command)
    if not binary_path:
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "offline",
            "detail": f"{command} command not found",
        }

    if command == "codex":
        config_problem = codex_config_problem()
        if config_problem:
            return {
                "command": binary_path,
                "configured": False,
                "online": False,
                "ready": False,
                "status": "offline",
                "detail": config_problem,
            }

    version_result = cli_version(command)
    if version_result.get("error") == "timeout":
        return {
            "command": binary_path,
            "online": False,
            "ready": False,
            "status": "offline",
            "detail": "version check timed out",
        }
    if version_result.get("error"):
        return {
            "command": binary_path,
            "online": False,
            "ready": False,
            "status": "offline",
            "detail": str(version_result["error"]),
        }

    result: dict[str, Any] = {
        "command": binary_path,
        "online": version_result["returncode"] == 0,
        "ready": version_result["returncode"] == 0,
        "status": "online" if version_result["returncode"] == 0 else "offline",
        "detail": version_result["display"],
        "cli_version": version_result["display"],
    }
    if smoke and result["ready"]:
        smoke_result = smoke_test_cli(config)
        result.update(smoke_result)
    return result


def api_model_status(config: ModelConfig, env: dict[str, str], smoke: bool) -> dict[str, Any]:
    api_key_env = config.api_key_env or default_api_key_env(config.provider)
    api_key = env.get(api_key_env, "")
    if not api_key:
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "unconfigured",
            "detail": f"missing {api_key_env}",
            "api_key_env": api_key_env,
        }
    if not config.model:
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "unconfigured",
            "detail": "missing model",
            "api_key_env": api_key_env,
        }
    if config.provider in {"openai-compatible", "compatible"} and not (config.base_url or config.endpoint):
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "unconfigured",
            "detail": "missing base_url or endpoint",
            "api_key_env": api_key_env,
        }
    result: dict[str, Any] = {
        "configured": True,
        "online": True,
        "ready": True,
        "status": "online",
        "detail": f"{config.provider or 'api'} configured",
        "api_key_env": api_key_env,
    }
    if smoke:
        result.update(smoke_test_api(config))
    return result


def agent_model_status(config: ModelConfig, smoke: bool) -> dict[str, Any]:
    base_model = str(config.base_model or "").strip()
    if not base_model:
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "unconfigured",
            "detail": "missing base_model",
        }

    base_config = None
    for candidate in load_model_configs(include_disabled=False):
        if candidate.id == base_model:
            base_config = candidate
            break
    if not base_config:
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "unconfigured",
            "detail": f"base model not ready or not configured: {base_model}",
        }
    if base_config.type == "agent":
        return {
            "configured": False,
            "online": False,
            "ready": False,
            "status": "unconfigured",
            "detail": "agent base_model cannot be another agent",
        }

    base_status_result = model_status(base_config, smoke=False)
    ready = bool(base_status_result.get("ready") or base_status_result.get("online"))
    runtime_model = base_status_result.get("runtime_model") or base_model
    return {
        "configured": ready,
        "online": ready,
        "ready": ready,
        "status": "online" if ready else "offline",
        "detail": (
            f"base model {base_config.label} ready"
            if ready
            else f"base model {base_config.label} unavailable: {base_status_result.get('detail') or 'unknown'}"
        ),
        "runtime_model": f"{config.label} via {runtime_model}",
        "runtime_model_source": f"base model: {base_model}",
        "base_status": base_status_result,
        "smoke": smoke,
    }


def default_api_key_env(provider: str) -> str:
    provider = provider.lower()
    if provider == "openai":
        return "OPENAI_API_KEY"
    if provider == "anthropic":
        return "ANTHROPIC_API_KEY"
    return "API_KEY"


def smoke_test_cli(config: ModelConfig) -> dict[str, Any]:
    runtime_model, _ = runtime_model_for_config(config)
    command = config.command or config.id
    if command == "codex":
        cmd = [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox",
            "read-only",
        ]
        if runtime_model:
            cmd.extend(["--model", runtime_model])
        cmd.append("-")
    elif command == "claude":
        cmd = [
            "claude",
            "-p",
            "--output-format",
            "text",
            "--no-session-persistence",
            "--permission-mode",
            "dontAsk",
        ]
        if runtime_model:
            cmd.extend(["--model", runtime_model])
    else:
        return {"ready": True, "detail": "basic CLI check passed"}

    try:
        result = subprocess.run(
            cmd,
            input="Reply exactly: OK",
            text=True,
            capture_output=True,
            cwd=PROJECT_ROOT,
            timeout=45,
        )
    except subprocess.TimeoutExpired:
        return {"online": False, "ready": False, "status": "offline", "detail": "smoke test timed out"}
    detail = "smoke test passed" if result.returncode == 0 else tail(result.stderr or result.stdout)
    return {
        "online": result.returncode == 0,
        "ready": result.returncode == 0,
        "status": "online" if result.returncode == 0 else "offline",
        "detail": detail,
        "smoke_command": printable_command(cmd),
    }


def smoke_test_api(config: ModelConfig) -> dict[str, Any]:
    try:
        text, _metadata = call_api_model(config, "Reply exactly: OK", timeout=min(config.timeout, 45))
    except Exception as exc:
        return {"online": False, "ready": False, "status": "offline", "detail": str(exc)}
    return {
        "online": True,
        "ready": True,
        "status": "online",
        "detail": "smoke test passed" if text.strip() else "empty smoke response",
    }


def all_model_statuses(smoke: bool = False, include_disabled: bool = False) -> dict[str, Any]:
    models = [model_status(config, smoke=smoke) for config in load_model_configs(include_disabled=include_disabled)]
    return {
        "checked_at": current_iso(),
        "smoke": smoke,
        "models": models,
    }


def model_config_payload() -> dict[str, Any]:
    env = load_local_env()
    configs = load_model_configs(include_disabled=True)
    return {
        "paths": {
            "env": str(LOCAL_ENV_PATH),
            "models": str(LOCAL_MODELS_PATH),
        },
        "providers": [
            {"id": "openai", "label": "OpenAI Responses API"},
            {"id": "anthropic", "label": "Anthropic Messages API"},
            {"id": "openai-compatible", "label": "OpenAI-compatible API"},
        ],
        "capability_options": [
            {"id": key, "label": value}
            for key, value in STANDARD_CAPABILITIES.items()
        ],
        "models": [public_model_config(config, env) for config in configs],
    }


def public_model_config(config: ModelConfig, env: dict[str, str]) -> dict[str, Any]:
    api_key_env = config.api_key_env or default_api_key_env(config.provider)
    return {
        "id": config.id,
        "label": config.label,
        "type": config.type,
        "enabled": config.enabled,
        "provider": config.provider,
        "command": config.command,
        "model": config.model,
        "api_key_env": api_key_env if config.type == "api" else "",
        "has_api_key": bool(api_key_env and env.get(api_key_env)),
        "base_url": config.base_url,
        "endpoint": config.endpoint,
        "max_tokens": config.max_tokens,
        "timeout": config.timeout,
        "capabilities": normalize_capabilities(config.capabilities),
        "capability_options": [
            {"id": key, "label": value}
            for key, value in STANDARD_CAPABILITIES.items()
        ],
        "tools": config.tools,
        "base_model": config.base_model,
        "runtime": config.runtime,
        "approval_required": config.approval_required,
        "max_steps": config.max_steps,
        "runtime_policy": normalize_runtime_policy(config.runtime_policy),
        "source": config.source,
        "editable": config.source == "config/models.local.toml" or config.type == "api",
    }


def save_api_model(payload: dict[str, Any]) -> dict[str, Any]:
    model_id = validate_model_id(payload.get("id"))
    provider = str(payload.get("provider") or "").strip().lower()
    if provider not in API_PROVIDERS:
        raise ValueError("provider must be openai, anthropic, or openai-compatible")

    label = str(payload.get("label") or model_id).strip()[:80]
    model_name = clean_model_name(payload.get("model"))
    if not model_name:
        raise ValueError("model is required")

    api_key_env = validate_env_name(payload.get("api_key_env") or generated_api_key_env(model_id))
    api_key = str(payload.get("api_key") or "").strip()
    if api_key:
        update_env_value(api_key_env, api_key)

    section = {
        "enabled": bool(payload.get("enabled", True)),
        "type": "api",
        "provider": provider,
        "label": label,
        "model": model_name,
        "api_key_env": api_key_env,
        "capabilities": normalize_capabilities(payload.get("capabilities") or ["text"]),
        "max_tokens": int(payload.get("max_tokens") or 4096),
        "timeout": int(payload.get("timeout") or 120),
    }
    base_url = str(payload.get("base_url") or "").strip()
    endpoint = str(payload.get("endpoint") or "").strip()
    if base_url:
        section["base_url"] = base_url
    if endpoint:
        section["endpoint"] = endpoint

    data = load_local_models_data()
    models = data.setdefault("models", {})
    if not isinstance(models, dict):
        models = {}
        data["models"] = models
    models[model_id] = section
    write_local_models_data(data)
    return model_config_payload()


def save_agent_model(payload: dict[str, Any]) -> dict[str, Any]:
    model_id = validate_model_id(payload.get("id"))
    label = str(payload.get("label") or model_id).strip()[:80]
    base_model = validate_base_model(payload.get("base_model"), model_id)
    tools = normalize_tools(payload.get("tools"))
    approval_required = normalize_tool_names(payload.get("approval_required"))
    max_steps = bounded_int(payload.get("max_steps"), default=6, minimum=1, maximum=12)
    timeout = bounded_int(payload.get("timeout"), default=900, minimum=30, maximum=3600)
    runtime_policy = normalize_runtime_policy(payload.get("runtime_policy"))
    runtime_policy.pop("resolved_mode", None)
    runtime_policy.pop("mode_reason", None)

    section = {
        "enabled": bool(payload.get("enabled", True)),
        "type": "agent",
        "label": label,
        "base_model": base_model,
        "runtime": "native",
        "capabilities": normalize_capabilities(payload.get("capabilities") or ["text", "files", "file_read", "streaming"]),
        "tools": tools,
        "approval_required": approval_required,
        "max_steps": max_steps,
        "timeout": timeout,
        "runtime_policy": runtime_policy,
    }

    data = load_local_models_data()
    models = data.setdefault("models", {})
    if not isinstance(models, dict):
        models = {}
        data["models"] = models
    models[model_id] = section
    write_local_models_data(data)
    return model_config_payload()


def validate_base_model(value: object, agent_id: str) -> str:
    base_model = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,80}", base_model):
        raise ValueError("base_model is required")
    if base_model == agent_id:
        raise ValueError("agent cannot use itself as base_model")
    candidates = {config.id: config for config in load_model_configs(include_disabled=True)}
    config = candidates.get(base_model)
    if not config:
        raise ValueError(f"base model not configured: {base_model}")
    if config.type == "agent":
        raise ValueError("base_model cannot be another agent")
    return base_model


def normalize_tools(value: object) -> list[str]:
    allowed = {
        "app.get_state",
        "models.status",
        "project.search",
        "project.read",
        "chat.summarize",
        "ai.delegate",
        "fs.write",
        "fs.patch",
        "shell.run",
        "web.start",
        "web.check",
    }
    aliases = {
        "grep": "project.search",
        "list_files": "project.search",
        "read_file": "project.read",
        "write_file": "fs.write",
        "apply_patch": "fs.patch",
        "run_shell": "shell.run",
        "start_web": "web.start",
        "check_web": "web.check",
    }
    result: list[str] = []
    for item in normalize_tool_names(value):
        tool = aliases.get(item, item)
        if tool in allowed and tool not in result:
            result.append(tool)
    return result or [
        "app.get_state",
        "models.status",
        "project.search",
        "chat.summarize",
        "ai.delegate",
        "fs.write",
        "fs.patch",
        "shell.run",
        "web.start",
        "web.check",
    ]


def normalize_tool_names(value: object) -> list[str]:
    raw = value if isinstance(value, list) else [value]
    result: list[str] = []
    for item in raw:
        tool = str(item or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]{2,120}", tool):
            continue
        if tool not in result:
            result.append(tool)
    return result


def bounded_int(value: object, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value or default)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def validate_model_id(value: object) -> str:
    model_id = str(value or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9._-]{2,80}", model_id):
        raise ValueError("model id must be 2-80 chars: letters, numbers, dot, underscore, dash")
    if model_id in {"codex", "claude"}:
        raise ValueError("codex and claude are reserved built-in model ids")
    return model_id


def validate_env_name(value: object) -> str:
    name = str(value or "").strip()
    if not re.fullmatch(r"[A-Z_][A-Z0-9_]{1,120}", name):
        raise ValueError("api key env name must be uppercase letters, numbers, and underscores")
    return name


def normalize_capabilities(value: object) -> list[str]:
    raw = value if isinstance(value, list) else [value]
    result: list[str] = []
    for item in raw:
        capability = str(item or "").strip().lower().replace("-", "_")
        if capability not in STANDARD_CAPABILITIES:
            continue
        if capability not in result:
            result.append(capability)
    return result or ["text"]


def generated_api_key_env(model_id: str) -> str:
    normalized = re.sub(r"[^A-Za-z0-9]+", "_", model_id).strip("_").upper()
    return f"AI_DEBATE_{normalized}_API_KEY"


def load_local_models_data() -> dict[str, Any]:
    if not LOCAL_MODELS_PATH.exists():
        return {"models": {}}
    data = tomllib.loads(LOCAL_MODELS_PATH.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {"models": {}}
    return data


def write_local_models_data(data: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(exist_ok=True)
    models = data.get("models") if isinstance(data.get("models"), dict) else {}
    lines = [
        "# Local model configuration.",
        "# This file is ignored by git and can contain machine-specific model entries.",
        "",
    ]
    for model_id in sorted(models):
        raw = models[model_id]
        if not isinstance(raw, dict):
            continue
        lines.append(f"[models.{model_id}]")
        for key in (
            "enabled",
            "type",
            "provider",
            "label",
            "model",
            "api_key_env",
            "base_url",
            "endpoint",
            "capabilities",
            "base_model",
            "runtime",
            "tools",
            "approval_required",
            "max_steps",
            "runtime_policy",
            "max_tokens",
            "timeout",
        ):
            if key not in raw or raw[key] in ("", None):
                continue
            lines.append(f"{key} = {toml_value(raw[key])}")
        lines.append("")
    LOCAL_MODELS_PATH.write_text("\n".join(lines), encoding="utf-8")


def toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(toml_value(item) for item in value) + "]"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{key} = {toml_value(value[key])}" for key in sorted(value)) + " }"
    return json.dumps(str(value), ensure_ascii=False)


def update_env_value(key: str, value: str) -> None:
    existing_lines = LOCAL_ENV_PATH.read_text(encoding="utf-8").splitlines() if LOCAL_ENV_PATH.exists() else []
    rendered = f"{key}={shell_env_value(value)}"
    updated = False
    lines = []
    for line in existing_lines:
        if line.strip().startswith(f"{key}="):
            lines.append(rendered)
            updated = True
        else:
            lines.append(line)
    if not updated:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(rendered)
    LOCAL_ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def shell_env_value(value: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9._:/+=@-]+", value):
        return value
    return json.dumps(value)


def call_api_model(config: ModelConfig, prompt: str, timeout: int | None = None) -> tuple[str, dict[str, Any]]:
    provider = (config.provider or "").lower()
    if provider == "openai":
        return call_openai_responses(config, prompt, timeout)
    if provider == "anthropic":
        return call_anthropic_messages(config, prompt, timeout)
    if provider in {"openai-compatible", "compatible"}:
        return call_openai_compatible_chat(config, prompt, timeout)
    raise RuntimeError(f"unsupported api provider: {config.provider}")


def call_openai_responses(config: ModelConfig, prompt: str, timeout: int | None = None) -> tuple[str, dict[str, Any]]:
    env = load_local_env()
    api_key = env.get(config.api_key_env or "OPENAI_API_KEY", "")
    url = config.endpoint or "https://api.openai.com/v1/responses"
    payload = {
        "model": config.model,
        "input": prompt,
        "store": False,
    }
    data = post_json(
        url,
        payload,
        {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        timeout or config.timeout,
    )
    text = extract_openai_response_text(data)
    return text, {"adapter": "openai_responses", "endpoint": url, "response_id": data.get("id")}


def call_anthropic_messages(config: ModelConfig, prompt: str, timeout: int | None = None) -> tuple[str, dict[str, Any]]:
    env = load_local_env()
    api_key = env.get(config.api_key_env or "ANTHROPIC_API_KEY", "")
    url = config.endpoint or "https://api.anthropic.com/v1/messages"
    payload = {
        "model": config.model,
        "max_tokens": config.max_tokens,
        "messages": [{"role": "user", "content": prompt}],
    }
    data = post_json(
        url,
        payload,
        {
            "x-api-key": api_key,
            "anthropic-version": DEFAULT_ANTHROPIC_VERSION,
            "Content-Type": "application/json",
        },
        timeout or config.timeout,
    )
    parts = [
        block.get("text", "")
        for block in data.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    ]
    return "\n".join(part for part in parts if part).strip(), {
        "adapter": "anthropic_messages",
        "endpoint": url,
        "response_id": data.get("id"),
        "stop_reason": data.get("stop_reason"),
    }


def call_openai_compatible_chat(config: ModelConfig, prompt: str, timeout: int | None = None) -> tuple[str, dict[str, Any]]:
    env = load_local_env()
    api_key = env.get(config.api_key_env or "API_KEY", "")
    if config.endpoint:
        url = config.endpoint
    else:
        url = config.base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": config.model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": config.max_tokens,
    }
    data = post_json(
        url,
        payload,
        {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        timeout or config.timeout,
    )
    choices = data.get("choices") or []
    if not choices:
        return "", {"adapter": "openai_compatible_chat", "endpoint": url}
    message = choices[0].get("message") or {}
    return str(message.get("content") or "").strip(), {
        "adapter": "openai_compatible_chat",
        "endpoint": url,
        "response_id": data.get("id"),
    }


def post_json(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: int) -> dict[str, Any]:
    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=encoded, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {exc.code}: {tail(body, 700)}") from exc


def extract_openai_response_text(data: dict[str, Any]) -> str:
    output_text = data.get("output_text")
    if isinstance(output_text, str) and output_text.strip():
        return output_text.strip()
    parts: list[str] = []
    for item in data.get("output", []) or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content", []) or []:
            if not isinstance(content, dict):
                continue
            if content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(str(content["text"]))
    return "\n".join(parts).strip()


def tail(text: str, limit: int = 1200) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[-limit:]
