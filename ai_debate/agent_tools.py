from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_debate.cli import PROJECT_ROOT
from ai_debate.model_registry import all_model_statuses


TOOL_OUTPUT_LIMIT = 12000
SEARCH_OUTPUT_LIMIT = 9000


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
    requested = tool_ids or ["app.get_state", "models.status", "project.search", "chat.summarize"]
    result: list[str] = []
    for tool_id in requested:
        if tool_id in TOOLS and tool_id not in result:
            result.append(tool_id)
    return result


def execute_tool(tool_id: str, args: dict[str, Any] | None, context: dict[str, Any]) -> dict[str, Any]:
    if tool_id not in TOOLS:
        raise ValueError(f"unknown tool: {tool_id}")
    args = args or {}
    if tool_id == "app.get_state":
        return app_state(context)
    if tool_id == "models.status":
        return models_status()
    if tool_id == "project.search":
        return project_search(str(args.get("query") or context.get("search_query") or "agent"))
    if tool_id == "project.read":
        return project_read(str(args.get("path") or "README.md"))
    if tool_id == "chat.summarize":
        return chat_summary(context)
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


def project_search(query: str) -> dict[str, Any]:
    query = clean_query(query)
    if not query:
        query = "agent"
    rg_path = shutil.which("rg")
    if not rg_path:
        return {"summary": "rg not found，无法搜索项目。", "data": {"query": query, "matches": []}}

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
        str(PROJECT_ROOT),
    ]
    result = subprocess.run(cmd, text=True, capture_output=True, cwd=PROJECT_ROOT, timeout=12)
    output = result.stdout.strip()
    if not output and query != "agent":
        return project_search("agent")
    lines = output.splitlines()[:40]
    summary = f"搜索 `{query}` 找到 {len(output.splitlines()) if output else 0} 条结果。"
    return {
        "summary": summary,
        "data": {
            "query": query,
            "returncode": result.returncode,
            "matches": lines,
            "truncated": len(output) > SEARCH_OUTPUT_LIMIT or len(output.splitlines()) > len(lines),
        },
        "preview": truncate("\n".join(lines), SEARCH_OUTPUT_LIMIT),
    }


def project_read(relative_path: str) -> dict[str, Any]:
    path = safe_project_path(relative_path)
    if not path.exists() or not path.is_file():
        return {"summary": f"文件不存在：{relative_path}", "data": {"path": relative_path}}
    text = path.read_text(encoding="utf-8", errors="replace")
    return {
        "summary": f"已读取 {path.relative_to(PROJECT_ROOT)}，{len(text)} 字符。",
        "data": {
            "path": str(path.relative_to(PROJECT_ROOT)),
            "chars": len(text),
            "truncated": len(text) > TOOL_OUTPUT_LIMIT,
        },
        "preview": truncate(text, TOOL_OUTPUT_LIMIT),
    }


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


def safe_project_path(relative_path: str) -> Path:
    cleaned = relative_path.strip().lstrip("/")
    path = (PROJECT_ROOT / cleaned).resolve()
    if PROJECT_ROOT.resolve() not in path.parents and path != PROJECT_ROOT.resolve():
        raise ValueError("path is outside project root")
    excluded = {"chats", "debates", "logs", "web_inputs", ".git"}
    if path.relative_to(PROJECT_ROOT).parts and path.relative_to(PROJECT_ROOT).parts[0] in excluded:
        raise ValueError("path is not readable by agent")
    return path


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
