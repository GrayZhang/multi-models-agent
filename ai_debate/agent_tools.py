from __future__ import annotations

import json
import os
import re
import shutil
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib import error as url_error
from urllib import request as url_request

from ai_debate.cli import PROJECT_ROOT
from ai_debate.agent_policy import mode_label, safe_slug
from ai_debate.model_registry import all_model_statuses


TOOL_OUTPUT_LIMIT = 12000
SEARCH_OUTPUT_LIMIT = 9000
WRITE_CONTENT_LIMIT = 240000
PATCH_CONTENT_LIMIT = 400000
SHELL_OUTPUT_LIMIT = 12000
DEFAULT_WEB_URL = "http://127.0.0.1:8787"
READ_BLOCKED_ROOTS = {
    ".env",
    ".env.local",
    ".git",
    ".agent_sandbox",
    "chats",
    "debates",
    "logs",
    "web_inputs",
    "config/models.local.toml",
    "frontend/node_modules",
    "frontend/dist",
}
WRITE_BLOCKED_ROOTS = {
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
}
SANDBOX_IGNORE_NAMES = {
    ".env",
    ".env.local",
    ".git",
    ".agent_sandbox",
    "__pycache__",
    ".pytest_cache",
    "chats",
    "debates",
    "logs",
    "web_inputs",
    "video",
    "dist",
    "node_modules",
}


@dataclass(frozen=True)
class AgentTool:
    id: str
    label: str
    description: str
    risk: str = "read"


TOOLS: dict[str, AgentTool] = {
    "app.get_state": AgentTool(
        id="app.get_state",
        label="读取当前应用状态",
        description="读取当前会话标题、消息数量和正在运行的模型。",
    ),
    "models.status": AgentTool(
        id="models.status",
        label="读取模型状态",
        description="读取 Codex、Claude Code、API 模型和 Agent 的在线状态。",
    ),
    "project.search": AgentTool(
        id="project.search",
        label="搜索项目文件",
        description="在当前项目内用固定字符串搜索相关代码或文档。",
    ),
    "project.read": AgentTool(
        id="project.read",
        label="读取项目文件",
        description="读取当前项目内的白名单文本文件。",
    ),
    "chat.summarize": AgentTool(
        id="chat.summarize",
        label="汇总当前会话",
        description="汇总当前会话的消息数量、最后一条用户消息和附件数量。",
    ),
    "ai.delegate": AgentTool(
        id="ai.delegate",
        label="AI 自动补位",
        description="当当前 Agent 缺少联网、抓取等能力时，自动委托给一个具备该能力的模型。",
    ),
    "fs.write": AgentTool(
        id="fs.write",
        label="写入项目文件",
        description="在项目目录内创建、覆盖或追加 UTF-8 文本文件。",
        risk="write",
    ),
    "fs.patch": AgentTool(
        id="fs.patch",
        label="应用代码补丁",
        description="在项目目录内应用 unified diff 补丁。",
        risk="write",
    ),
    "shell.run": AgentTool(
        id="shell.run",
        label="运行受控命令",
        description="运行白名单内的本地开发命令，例如 doctor、bootstrap、npm build。",
        risk="execute",
    ),
    "web.start": AgentTool(
        id="web.start",
        label="启动本地 Web",
        description="启动本地 Web 服务或确认它已经在 127.0.0.1 运行。",
        risk="execute",
    ),
    "web.check": AgentTool(
        id="web.check",
        label="检查本地 Web",
        description="检查本地 Web health 和模型状态接口。",
    ),
}

DEFAULT_AGENT_TOOLS = [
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
TOOL_ALIASES = {
    "grep": "project.search",
    "list_files": "project.search",
    "read_file": "project.read",
    "write_file": "fs.write",
    "apply_patch": "fs.patch",
    "run_shell": "shell.run",
    "start_web": "web.start",
    "check_web": "web.check",
}


def tool_manifest(tool_ids: list[str]) -> list[dict[str, str]]:
    allowed = allowed_tool_ids(tool_ids)
    return [
        {
            "id": tool.id,
            "label": tool.label,
            "description": tool.description,
            "risk": tool.risk,
        }
        for tool in (TOOLS[tool_id] for tool_id in allowed)
    ]


def allowed_tool_ids(tool_ids: list[str]) -> list[str]:
    requested = tool_ids or DEFAULT_AGENT_TOOLS
    result: list[str] = []
    for tool_id in requested:
        tool_id = TOOL_ALIASES.get(tool_id, tool_id)
        if tool_id in TOOLS and tool_id not in result:
            result.append(tool_id)
    return result


def execute_tool(tool_id: str, args: dict[str, Any] | None, context: dict[str, Any]) -> dict[str, Any]:
    if tool_id not in TOOLS:
        raise ValueError(f"unknown tool: {tool_id}")
    args = args or {}
    ensure_tool_allowed_by_policy(tool_id, context)
    if tool_id == "app.get_state":
        return app_state(context)
    if tool_id == "models.status":
        return models_status()
    if tool_id == "project.search":
        return project_search(str(args.get("query") or context.get("search_query") or "agent"), context)
    if tool_id == "project.read":
        return project_read(str(args.get("path") or "README.md"), context)
    if tool_id == "chat.summarize":
        return chat_summary(context)
    if tool_id == "ai.delegate":
        return {
            "summary": "AI 自动补位会由 Agent 运行时按需触发，不需要作为普通工具单独执行。",
            "data": {"runtime_managed": True},
        }
    if tool_id == "fs.write":
        return fs_write(args, context)
    if tool_id == "fs.patch":
        return fs_patch(args, context)
    if tool_id == "shell.run":
        return shell_run(args, context)
    if tool_id == "web.start":
        return web_start(args, context)
    if tool_id == "web.check":
        return web_check(args)
    raise ValueError(f"unimplemented tool: {tool_id}")


def app_state(context: dict[str, Any]) -> dict[str, Any]:
    session = context.get("session") or {}
    messages = session.get("messages") or []
    return {
        "summary": f"当前会话「{session.get('title') or '新对话'}」共有 {len(messages)} 条消息。",
        "data": {
            "chat_id": session.get("id"),
            "title": session.get("title"),
            "status": session.get("status"),
            "active_model": session.get("active_model"),
            "message_count": len(messages),
        },
    }


def models_status() -> dict[str, Any]:
    payload = all_model_statuses(smoke=False)
    models = payload.get("models") or []
    brief = []
    for item in models:
        state = "ready" if item.get("ready") else item.get("status") or "offline"
        runtime = item.get("runtime_model") or item.get("detail") or ""
        brief.append(f"{item.get('label') or item.get('id')}: {state} ({runtime})")
    return {
        "summary": "；".join(brief) if brief else "未检测到模型配置。",
        "data": payload,
    }


def project_search(query: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    query = clean_query(query)
    if not query:
        query = "agent"
    rg_path = shutil.which("rg")
    if not rg_path:
        return {"summary": "rg not found，无法搜索项目。", "data": {"query": query, "matches": []}}
    root = active_workspace_root(context or {})

    cmd = [
        rg_path,
        "-n",
        "-S",
        "-F",
        "--glob",
        "!chats/**",
        "--glob",
        "!debates/**",
        "--glob",
        "!logs/**",
        "--glob",
        "!web_inputs/**",
        "--glob",
        "!video/**",
        query,
        str(root),
    ]
    result = subprocess.run(cmd, text=True, capture_output=True, cwd=root, timeout=12)
    output = result.stdout.strip()
    if not output and query != "agent":
        return project_search("agent", context)
    lines = output.splitlines()[:40]
    summary = f"搜索 `{query}` 找到 {len(output.splitlines()) if output else 0} 条结果。"
    return {
        "summary": summary,
        "data": {
            "query": query,
            "workspace": workspace_label(root),
            "returncode": result.returncode,
            "matches": lines,
            "truncated": len(output) > SEARCH_OUTPUT_LIMIT or len(output.splitlines()) > len(lines),
        },
        "preview": truncate("\n".join(lines), SEARCH_OUTPUT_LIMIT),
    }


def project_read(relative_path: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    root = active_workspace_root(context or {})
    path = safe_workspace_path(relative_path, root, blocked_roots=READ_BLOCKED_ROOTS)
    if not path.exists() or not path.is_file():
        return {"summary": f"文件不存在：{relative_path}", "data": {"path": relative_path}}
    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        "summary": f"已读取 {path.relative_to(root)}，{len(text)} 字符。",
        "data": {
            "path": str(path.relative_to(root)),
            "workspace": workspace_label(root),
            "chars": len(text),
            "truncated": len(text) > TOOL_OUTPUT_LIMIT,
        },
        "preview": truncate(text, TOOL_OUTPUT_LIMIT),
    }


def fs_write(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    relative_path = str(args.get("path") or "").strip()
    if not relative_path:
        raise ValueError("path is required")
    content = str(args.get("content") or "")
    if len(content) > WRITE_CONTENT_LIMIT:
        raise ValueError(f"content too large: {len(content)} chars")
    mode = str(args.get("mode") or "overwrite").strip().lower()
    if mode not in {"overwrite", "append", "create"}:
        raise ValueError("mode must be overwrite, append, or create")
    root = active_workspace_root(context or {}, for_write=True)
    path = safe_workspace_path(relative_path, root, blocked_roots=WRITE_BLOCKED_ROOTS)
    if path.exists() and not path.is_file():
        raise ValueError("path is not a file")
    if mode == "create" and path.exists():
        raise ValueError("file already exists")
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode == "append":
        with path.open("a", encoding="utf-8") as handle:
            handle.write(content)
    else:
        path.write_text(content, encoding="utf-8")
    return {
        "summary": f"已{('追加' if mode == 'append' else '写入')} {workspace_label(root)}:{path.relative_to(root)}，{len(content)} 字符。",
        "data": {"path": str(path.relative_to(root)), "workspace": workspace_label(root), "chars": len(content), "mode": mode},
        "preview": truncate(content, 1600),
    }


def fs_patch(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    patch = str(args.get("patch") or "")
    if not patch.strip():
        raise ValueError("patch is required")
    if len(patch) > PATCH_CONTENT_LIMIT:
        raise ValueError(f"patch too large: {len(patch)} chars")
    touched = patch_touched_paths(patch)
    if not touched:
        raise ValueError("patch does not include file paths")
    root = active_workspace_root(context or {}, for_write=True)
    for relative_path in touched:
        safe_workspace_path(relative_path, root, blocked_roots=WRITE_BLOCKED_ROOTS)
    check = subprocess.run(
        ["git", "apply", "--check", "--whitespace=nowarn"],
        input=patch,
        text=True,
        capture_output=True,
        cwd=root,
        timeout=20,
    )
    if check.returncode != 0:
        raise ValueError(f"patch check failed: {tail_text(check.stderr or check.stdout)}")
    result = subprocess.run(
        ["git", "apply", "--whitespace=nowarn"],
        input=patch,
        text=True,
        capture_output=True,
        cwd=root,
        timeout=20,
    )
    if result.returncode != 0:
        raise ValueError(f"patch apply failed: {tail_text(result.stderr or result.stdout)}")
    return {
        "summary": f"已在 {workspace_label(root)} 应用补丁，涉及 {len(touched)} 个文件。",
        "data": {"paths": sorted(touched), "workspace": workspace_label(root), "chars": len(patch)},
        "preview": truncate("\n".join(sorted(touched)), 1600),
    }


def shell_run(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    command = str(args.get("command") or "").strip()
    if not command:
        raise ValueError("command is required")
    root = active_workspace_root(context or {}, for_write=True)
    cwd_value = str(args.get("cwd") or ".")
    cwd = safe_workspace_path(cwd_value, root, blocked_roots=WRITE_BLOCKED_ROOTS)
    if not cwd.exists() or not cwd.is_dir():
        raise ValueError("cwd must be an existing project directory")
    timeout = bounded_timeout(args.get("timeout"), default=120, minimum=5, maximum=600)
    argv = shlex.split(command)
    allowed, reason = shell_command_allowed(argv)
    if not allowed:
        raise ValueError(reason)
    result = subprocess.run(
        argv,
        text=True,
        capture_output=True,
        cwd=cwd,
        timeout=timeout,
        env=tool_env(),
    )
    summary = f"命令退出码 {result.returncode}: {command}"
    return {
        "summary": summary,
        "data": {
            "command": command,
            "cwd": str(cwd.relative_to(root)),
            "workspace": workspace_label(root),
            "returncode": result.returncode,
            "stdout": truncate(result.stdout, SHELL_OUTPUT_LIMIT),
            "stderr": truncate(result.stderr, SHELL_OUTPUT_LIMIT),
        },
        "preview": truncate("\n".join(part for part in [result.stdout, result.stderr] if part), SHELL_OUTPUT_LIMIT),
    }


def web_check(args: dict[str, Any]) -> dict[str, Any]:
    base_url = normalize_local_base_url(str(args.get("base_url") or DEFAULT_WEB_URL))
    health = fetch_local_json(f"{base_url}/api/health")
    status = fetch_local_json(f"{base_url}/api/models/status")
    models = status.get("models") if isinstance(status, dict) else []
    ready = [item.get("label") or item.get("id") for item in models or [] if item.get("ready")]
    return {
        "summary": f"Web 服务可用，ready 模型 {len(ready)} 个。",
        "data": {"base_url": base_url, "health": health, "ready_models": ready, "model_count": len(models or [])},
        "preview": json.dumps({"health": health, "ready_models": ready}, ensure_ascii=False, indent=2),
    }


def web_start(args: dict[str, Any], context: dict[str, Any] | None = None) -> dict[str, Any]:
    base_url = normalize_local_base_url(str(args.get("base_url") or DEFAULT_WEB_URL))
    try:
        checked = web_check({"base_url": base_url})
        checked["summary"] = f"Web 服务已经在运行：{base_url}"
        return checked
    except Exception:
        pass
    log_path = PROJECT_ROOT / "logs" / "agent-web-start.log"
    log_path.parent.mkdir(exist_ok=True)
    with log_path.open("a", encoding="utf-8") as log_file:
        subprocess.Popen(
            ["./scripts/start-web.sh"],
            cwd=active_workspace_root(context or {}),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
            env=tool_env(),
        )
    for _ in range(20):
        try:
            checked = web_check({"base_url": base_url})
            checked["summary"] = f"已启动 Web 服务：{base_url}"
            return checked
        except Exception:
            import time

            time.sleep(0.3)
    raise ValueError(f"Web 服务启动后未通过检查，查看 {log_path.relative_to(PROJECT_ROOT)}")


def chat_summary(context: dict[str, Any]) -> dict[str, Any]:
    session = context.get("session") or {}
    messages = session.get("messages") or []
    last_user = ""
    attachment_count = 0
    for message in reversed(messages):
        if message.get("role") == "user" and not last_user:
            last_user = str(message.get("content") or "")
        attachment_count += len(message.get("attachments") or [])
    return {
        "summary": f"会话 {len(messages)} 条消息，附件 {attachment_count} 个。最后用户消息：{truncate(last_user, 240)}",
        "data": {
            "message_count": len(messages),
            "attachment_count": attachment_count,
            "last_user_message": last_user,
        },
    }


def safe_project_path(relative_path: str, blocked_roots: set[str] | None = None) -> Path:
    return safe_workspace_path(relative_path, PROJECT_ROOT.resolve(), blocked_roots)


def safe_workspace_path(relative_path: str, root: Path, blocked_roots: set[str] | None = None) -> Path:
    cleaned = relative_path.strip().lstrip("/")
    if not cleaned or cleaned == ".":
        return root.resolve()
    root = root.resolve()
    path = (root / cleaned).resolve()
    if root not in path.parents and path != root:
        raise ValueError("path is outside agent workspace")
    relative = path.relative_to(root)
    blocked = READ_BLOCKED_ROOTS if blocked_roots is None else blocked_roots
    if is_blocked_path(relative, blocked):
        raise ValueError("path is protected by agent policy")
    return path


def active_workspace_root(context: dict[str, Any], for_write: bool = False) -> Path:
    policy = context.get("runtime_policy") if isinstance(context.get("runtime_policy"), dict) else {}
    mode = str(policy.get("resolved_mode") or "read_only")
    if mode == "sandbox":
        return ensure_sandbox_workspace(context)
    configured = str(policy.get("workspace_root") or PROJECT_ROOT)
    root = Path(configured).expanduser().resolve()
    project_root = PROJECT_ROOT.resolve()
    if root != project_root and project_root not in root.parents:
        return project_root
    return root


def ensure_sandbox_workspace(context: dict[str, Any]) -> Path:
    existing = context.get("active_workspace_root")
    if existing:
        return Path(str(existing)).resolve()
    policy = context.get("runtime_policy") if isinstance(context.get("runtime_policy"), dict) else {}
    sandbox_root = str(policy.get("sandbox_root") or ".agent_sandbox").strip().lstrip("/") or ".agent_sandbox"
    base = safe_project_path(sandbox_root, blocked_roots=set())
    chat_id = safe_slug(context.get("chat_id"), "session")
    target = (base / "worktrees" / chat_id).resolve()
    if not target.exists():
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(PROJECT_ROOT, target, ignore=sandbox_ignore)
        link_frontend_node_modules(target)
    context["active_workspace_root"] = str(target)
    return target


def sandbox_ignore(_directory: str, names: list[str]) -> set[str]:
    ignored = {name for name in names if name in SANDBOX_IGNORE_NAMES}
    if "models.local.toml" in names and Path(_directory).name == "config":
        ignored.add("models.local.toml")
    return ignored


def link_frontend_node_modules(target: Path) -> None:
    source = PROJECT_ROOT / "frontend" / "node_modules"
    link = target / "frontend" / "node_modules"
    if source.exists() and not link.exists():
        try:
            os.symlink(source, link, target_is_directory=True)
        except OSError:
            pass


def workspace_label(root: Path) -> str:
    root = root.resolve()
    try:
        relative = root.relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        return str(root)
    if not relative.parts:
        return "project"
    return str(relative)


def ensure_tool_allowed_by_policy(tool_id: str, context: dict[str, Any]) -> None:
    policy = context.get("runtime_policy") if isinstance(context.get("runtime_policy"), dict) else {}
    mode = str(policy.get("resolved_mode") or "read_only")
    if tool_allowed_by_policy(tool_id, policy):
        return
    tool = TOOLS.get(tool_id)
    label = tool.label if tool else tool_id
    raise ValueError(f"{label} 在当前运行模式「{mode_label(mode)}」下不可用")


def tool_allowed_by_policy(tool_id: str, policy: dict[str, Any] | None) -> bool:
    tool = TOOLS.get(tool_id)
    if not tool:
        return False
    mode = str((policy or {}).get("resolved_mode") or "read_only")
    if mode == "read_only":
        return tool.risk == "read"
    if mode == "sandbox":
        return tool_id != "web.start"
    if mode == "project":
        return True
    return tool.risk == "read"


def is_blocked_path(relative_path: Path, blocked_roots: set[str]) -> bool:
    parts = relative_path.parts
    if not parts:
        return False
    first = parts[0]
    if first in blocked_roots:
        return True
    prefix = "/".join(parts[:2]) if len(parts) >= 2 else first
    return prefix in blocked_roots


def patch_touched_paths(patch: str) -> set[str]:
    paths: set[str] = set()
    for raw_line in patch.splitlines():
        line = raw_line.strip()
        if line.startswith("diff --git "):
            parts = line.split()
            for item in parts[2:4]:
                cleaned = clean_patch_path(item)
                if cleaned:
                    paths.add(cleaned)
        elif line.startswith(("--- ", "+++ ")):
            item = line.split(maxsplit=1)[1] if " " in line else ""
            cleaned = clean_patch_path(item)
            if cleaned:
                paths.add(cleaned)
    return paths


def clean_patch_path(value: str) -> str:
    path = value.strip()
    if not path or path == "/dev/null":
        return ""
    if path.startswith(("a/", "b/")):
        path = path[2:]
    return path


def shell_command_allowed(argv: list[str]) -> tuple[bool, str]:
    if not argv:
        return False, "empty command"
    if any(token in {";", "&&", "||", "|", ">", ">>", "<"} for token in argv):
        return False, "shell operators are not allowed"
    if argv[0] == "./scripts/doctor.sh":
        if "--smoke" in argv:
            return False, "doctor.sh --smoke may spend model/API quota and is not allowed from Agent tools"
        return True, ""
    if argv[0] == "./scripts/bootstrap.sh":
        return True, ""
    if argv[:3] == ["npm", "run", "build"]:
        return True, ""
    if argv[:3] == ["python3", "-m", "py_compile"]:
        return all(is_safe_compile_target(item) for item in argv[3:]), "py_compile targets must be project Python files"
    if argv[:2] == ["git", "status"]:
        return True, ""
    if argv[:2] == ["git", "diff"] and not any(item.startswith("--output") for item in argv):
        return True, ""
    return False, f"command is not in the Agent allowlist: {' '.join(argv)}"


def is_safe_compile_target(value: str) -> bool:
    try:
        path = safe_project_path(value, blocked_roots=WRITE_BLOCKED_ROOTS)
    except ValueError:
        return False
    return path.suffix == ".py"


def bounded_timeout(value: object, default: int, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = default
    return max(minimum, min(maximum, number))


def normalize_local_base_url(value: str) -> str:
    text = (value or DEFAULT_WEB_URL).rstrip("/")
    if not re.fullmatch(r"https?://(127\.0\.0\.1|localhost)(:\d+)?", text):
        raise ValueError("only localhost/127.0.0.1 web URLs are allowed")
    return text


def fetch_local_json(url: str) -> Any:
    try:
        with url_request.urlopen(url, timeout=5) as response:
            raw = response.read(2_000_000).decode("utf-8", errors="replace")
            return json.loads(raw)
    except (url_error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise ValueError(f"request failed for {url}: {exc}") from exc


def tool_env() -> dict[str, str]:
    import os

    env = dict(os.environ)
    env["PATH"] = (
        f"{Path.home()}/.local/bin:/Applications/Codex.app/Contents/Resources:"
        "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    )
    env["PYTHONPATH"] = f"{PROJECT_ROOT}:{env.get('PYTHONPATH', '')}".rstrip(":")
    return env


def tail_text(text: str, limit: int = 2000) -> str:
    value = text or ""
    return value[-limit:] if len(value) > limit else value


def clean_query(query: str) -> str:
    text = re.sub(r"\s+", " ", query or "").strip()
    if len(text) > 80:
        text = derive_query(text)
    return text[:80]


def derive_query(text: str) -> str:
    lowered = text.lower()
    candidates = [
        ("agent", ["agent", "代理", "工具调用"]),
        ("stream", ["stream", "流式", "sse"]),
        ("model", ["model", "模型"]),
        ("message", ["message", "聊天", "消息"]),
        ("config", ["config", "配置"]),
        ("attachment", ["attachment", "附件", "文件", "图片"]),
    ]
    for query, words in candidates:
        if any(word in lowered for word in words):
            return query
    return "agent"


def truncate(text: str, limit: int) -> str:
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n\n[truncated {len(text) - limit} chars]"


def tool_event_summary(result: dict[str, Any]) -> str:
    return str(result.get("summary") or "").strip() or "工具执行完成。"
