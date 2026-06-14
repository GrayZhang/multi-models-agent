from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ai_debate.cli import PROJECT_ROOT


RUNTIME_MODES = {"read_only", "sandbox", "project", "auto"}
NETWORK_POLICIES = {"disabled", "localhost", "internet"}
DEFAULT_BLOCKED_PATHS = [
    ".env",
    ".env.local",
    ".git",
    ".agent_sandbox",
    "chats",
    "debates",
    "logs",
    "web_inputs",
    "video",
    "config/models.local.toml",
    "frontend/node_modules",
    "frontend/dist",
]
DEFAULT_COMMAND_ALLOWLIST = [
    "./scripts/doctor.sh",
    "./scripts/bootstrap.sh",
    "npm run build",
    "python3 -m py_compile",
    "git status",
    "git diff",
]
DEFAULT_APPROVAL_REQUIRED = ["doctor_smoke", "destructive_shell", "sensitive_paths"]


def default_runtime_policy() -> dict[str, Any]:
    return {
        "mode": "auto",
        "resolved_mode": "read_only",
        "workspace_root": str(PROJECT_ROOT.resolve()),
        "sandbox_root": ".agent_sandbox",
        "network_policy": "localhost",
        "blocked_paths": list(DEFAULT_BLOCKED_PATHS),
        "command_allowlist": list(DEFAULT_COMMAND_ALLOWLIST),
        "approval_required": list(DEFAULT_APPROVAL_REQUIRED),
    }


def normalize_runtime_policy(value: object) -> dict[str, Any]:
    raw = value if isinstance(value, dict) else {}
    policy = default_runtime_policy()
    mode = str(raw.get("mode") or policy["mode"]).strip().lower().replace("-", "_")
    if mode in RUNTIME_MODES:
        policy["mode"] = mode
    policy["workspace_root"] = normalize_workspace_root(raw.get("workspace_root"))
    policy["sandbox_root"] = normalize_sandbox_root(raw.get("sandbox_root"))
    network_policy = str(raw.get("network_policy") or policy["network_policy"]).strip().lower()
    if network_policy in NETWORK_POLICIES:
        policy["network_policy"] = network_policy
    policy["blocked_paths"] = normalize_path_list(raw.get("blocked_paths"), DEFAULT_BLOCKED_PATHS)
    policy["command_allowlist"] = normalize_string_list(raw.get("command_allowlist"), DEFAULT_COMMAND_ALLOWLIST)
    policy["approval_required"] = normalize_string_list(raw.get("approval_required"), DEFAULT_APPROVAL_REQUIRED)
    return policy


def normalize_runtime_policy_override(value: object) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, Any] = {}
    mode = str(value.get("mode") or "").strip().lower().replace("-", "_")
    if mode in RUNTIME_MODES:
        result["mode"] = mode
    network_policy = str(value.get("network_policy") or "").strip().lower()
    if network_policy in NETWORK_POLICIES:
        result["network_policy"] = network_policy
    return result


def resolve_runtime_policy(config_policy: object, override: object, user_prompt: str) -> dict[str, Any]:
    policy = normalize_runtime_policy(config_policy)
    policy.update(normalize_runtime_policy_override(override))
    requested_mode = policy["mode"]
    policy["resolved_mode"] = infer_runtime_mode(user_prompt) if requested_mode == "auto" else requested_mode
    policy["mode_reason"] = mode_reason(requested_mode, policy["resolved_mode"], user_prompt)
    return policy


def infer_runtime_mode(user_prompt: str) -> str:
    text = (user_prompt or "").lower()
    if has_any(text, ["只读", "不要改", "别改", "不改文件", "先分析", "分析一下", "解释", "评价", "方案", "设计一下"]):
        return "read_only"
    if has_any(text, ["沙箱", "sandbox", "试一下", "先试", "做个版本看看", "跑一下看看", "先验证"]):
        return "sandbox"
    if has_any(
        text,
        [
            "直接改",
            "真实项目",
            "改代码",
            "开始写代码",
            "开始开发",
            "开动",
            "修复",
            "修一下",
            "实现",
            "落地",
            "跑构建",
            "npm run build",
            "启动服务",
            "更新本地网页",
        ],
    ):
        return "project"
    return "read_only"


def mode_reason(requested_mode: str, resolved_mode: str, user_prompt: str) -> str:
    if requested_mode != "auto":
        return f"用户或 Agent 默认策略指定为 {mode_label(resolved_mode)}。"
    if resolved_mode == "project":
        return "自动模式检测到用户要求改代码、修复、构建或启动服务。"
    if resolved_mode == "sandbox":
        return "自动模式检测到用户希望先试运行或在沙箱验证。"
    return "自动模式未检测到明确写入或执行授权，保持只读。"


def mode_label(mode: str) -> str:
    return {
        "read_only": "只读",
        "sandbox": "沙箱",
        "project": "项目目录",
        "auto": "自动",
    }.get(mode, mode)


def normalize_workspace_root(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return str(PROJECT_ROOT.resolve())
    path = Path(raw).expanduser()
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    resolved = path.resolve()
    project_root = PROJECT_ROOT.resolve()
    if resolved == project_root or project_root in resolved.parents:
        return str(resolved)
    return str(project_root)


def normalize_sandbox_root(value: object) -> str:
    raw = str(value or ".agent_sandbox").strip() or ".agent_sandbox"
    raw = raw.lstrip("/")
    if ".." in Path(raw).parts:
        return ".agent_sandbox"
    return raw[:160]


def normalize_path_list(value: object, default: list[str]) -> list[str]:
    return [
        item
        for item in normalize_string_list(value, default)
        if item and not Path(item).is_absolute() and ".." not in Path(item).parts
    ]


def normalize_string_list(value: object, default: list[str]) -> list[str]:
    raw = value if isinstance(value, list) else []
    result: list[str] = []
    for item in raw:
        text = str(item or "").strip()
        if not text or len(text) > 240:
            continue
        if text not in result:
            result.append(text)
    return result or list(default)


def has_any(text: str, needles: list[str]) -> bool:
    return any(needle in text for needle in needles)


def safe_slug(value: object, fallback: str = "session") -> str:
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "").strip()).strip("-")
    return text[:80] or fallback
