from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime
from typing import Any


TASK_KEYWORDS = [
    "开始",
    "开动",
    "做",
    "实现",
    "开发",
    "修复",
    "优化",
    "改",
    "部署",
    "提交",
    "继续",
    "跑",
    "测试",
    "验证",
    "接入",
    "配置",
    "build",
    "fix",
    "implement",
    "deploy",
    "commit",
    "test",
]
RISKY_ACTION_TOOLS = {"fs.write", "fs.patch", "shell.run", "web.start"}


def current_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def ensure_workflow(session: dict) -> None:
    session.setdefault("tasks", [])
    session.setdefault("runs", [])
    session.setdefault("approvals", [])
    session.setdefault("learnings", [])


def create_task(session: dict, title: str = "", source_message_id: str = "", description: str = "") -> dict:
    ensure_workflow(session)
    clean_title = title_from_text(title or description or session.get("title") or "新任务")
    task = {
        "id": next_id("task"),
        "title": clean_title,
        "description": description.strip(),
        "status": "active",
        "source_message_id": source_message_id,
        "run_ids": [],
        "approval_ids": [],
        "learning_ids": [],
        "created_at": current_iso(),
        "updated_at": current_iso(),
    }
    session["tasks"].append(task)
    return task


def create_task_from_latest_user(session: dict, title: str = "") -> dict:
    message = latest_user_message(session)
    source_id = str(message.get("id") or "") if message else ""
    source_text = str(message.get("content") or "") if message else ""
    return create_task(session, title or source_text or session.get("title") or "新任务", source_id, source_text)


def maybe_task_for_turn(session: dict, user_message: dict, model_type: str) -> str:
    ensure_workflow(session)
    active = active_task(session)
    if active:
        return str(active["id"])
    content = str(user_message.get("content") or "")
    if model_type == "agent" and looks_like_task(content):
        return str(create_task(session, content, str(user_message.get("id") or ""), content)["id"])
    return ""


def active_task(session: dict) -> dict | None:
    ensure_workflow(session)
    for task in reversed(session.get("tasks") or []):
        if task.get("status") in {"active", "blocked", "review"}:
            return task
    return None


def start_run(
    session: dict,
    *,
    model: str,
    model_type: str,
    user_message: dict,
    pending_message_id: str,
    runtime_policy_override: dict | None = None,
) -> dict | None:
    if model_type != "agent":
        return None
    ensure_workflow(session)
    task_id = maybe_task_for_turn(session, user_message, model_type)
    run = {
        "id": next_id("run"),
        "task_id": task_id,
        "model": model,
        "status": "running",
        "source_message_id": user_message.get("id") or "",
        "message_id": pending_message_id,
        "runtime_policy_override": runtime_policy_override or {},
        "event_count": 0,
        "events": [],
        "approval_ids": [],
        "recovery_of": "",
        "started_at": current_iso(),
        "updated_at": current_iso(),
    }
    session["runs"].append(run)
    if task_id:
        task = find_task(session, task_id)
        if task is not None:
            task.setdefault("run_ids", []).append(run["id"])
            task["status"] = "active"
            task["updated_at"] = current_iso()
    return run


def record_run_event(session: dict, run_id: str, event: dict) -> None:
    if not run_id:
        return
    ensure_workflow(session)
    run = find_run(session, run_id)
    if run is None:
        return
    event_record = trim_event(event)
    if event_seen(run, event_record):
        return
    run.setdefault("events", []).append(event_record)
    run["event_count"] = len(run.get("events") or [])
    run["updated_at"] = current_iso()
    if event_record.get("type") == "approval_required":
        approval = ensure_approval_for_event(session, run, event_record)
        if approval and approval["id"] not in run.setdefault("approval_ids", []):
            run["approval_ids"].append(approval["id"])


def finish_run(
    session: dict,
    run_id: str,
    *,
    status: str,
    message_id: str = "",
    summary: str = "",
    error: str = "",
    metadata: dict | None = None,
) -> None:
    if not run_id:
        return
    ensure_workflow(session)
    run = find_run(session, run_id)
    if run is None:
        return
    run["status"] = status
    run["message_id"] = message_id or run.get("message_id") or ""
    run["summary"] = summary.strip()[:500]
    run["error"] = error.strip()[:1000]
    if metadata:
        runtime_policy = metadata.get("runtime_policy")
        if isinstance(runtime_policy, dict):
            run["runtime_policy"] = runtime_policy
        run["capability_needs"] = metadata.get("capability_needs") or []
    run["finished_at"] = current_iso()
    run["updated_at"] = current_iso()
    update_task_after_run(session, run)


def record_events_from_metadata(session: dict, run_id: str, metadata: dict | None) -> None:
    if not run_id or not metadata:
        return
    for event in metadata.get("agent_events") or metadata.get("events") or []:
        if isinstance(event, dict):
            record_run_event(session, run_id, event)


def update_task_after_run(session: dict, run: dict) -> None:
    task_id = str(run.get("task_id") or "")
    if not task_id:
        return
    task = find_task(session, task_id)
    if task is None:
        return
    if run.get("status") == "failed":
        task["status"] = "blocked"
    elif pending_approvals_for_task(session, task_id):
        task["status"] = "review"
    elif run.get("status") in {"completed", "stopped"}:
        task["status"] = "active"
    task["updated_at"] = current_iso()


def ensure_approval_for_event(session: dict, run: dict, event: dict) -> dict | None:
    approval_key_value = str(event.get("approval_key") or "")
    if not approval_key_value:
        approval_key_value = approval_key(str(event.get("tool") or ""), event.get("args") or {})
    if not approval_key_value:
        return None
    for approval in session.get("approvals") or []:
        if approval.get("approval_key") == approval_key_value and approval.get("status") == "pending":
            return approval
    approval = {
        "id": next_id("approval"),
        "task_id": run.get("task_id") or "",
        "run_id": run.get("id") or "",
        "approval_key": approval_key_value,
        "action": event.get("tool") or event.get("action") or "",
        "args": event.get("args") or {},
        "reason": event.get("summary") or event.get("reason") or "高风险 Agent 操作需要确认。",
        "status": "pending",
        "created_at": current_iso(),
        "updated_at": current_iso(),
    }
    session.setdefault("approvals", []).append(approval)
    if approval["task_id"]:
        task = find_task(session, approval["task_id"])
        if task is not None:
            task.setdefault("approval_ids", []).append(approval["id"])
            task["status"] = "review"
            task["updated_at"] = current_iso()
    return approval


def decide_approval(session: dict, approval_id: str, status: str, note: str = "") -> dict:
    ensure_workflow(session)
    if status not in {"approved", "rejected"}:
        raise ValueError("approval status must be approved or rejected")
    approval = find_approval(session, approval_id)
    if approval is None:
        raise ValueError("approval not found")
    approval["status"] = status
    approval["note"] = note.strip()
    approval["updated_at"] = current_iso()
    task = find_task(session, str(approval.get("task_id") or ""))
    if task is not None:
        task["status"] = "active" if status == "approved" else "blocked"
        task["updated_at"] = current_iso()
    return approval


def has_approved_action(session: dict, tool_id: str, args: dict[str, Any]) -> dict | None:
    ensure_workflow(session)
    key = approval_key(tool_id, args)
    for approval in reversed(session.get("approvals") or []):
        if approval.get("status") != "approved":
            continue
        if approval.get("approval_key") == key:
            return approval
        if approval.get("action") == tool_id:
            return approval
    return None


def action_requires_approval(tool_id: str, runtime_policy: dict | None) -> bool:
    mode = str((runtime_policy or {}).get("resolved_mode") or (runtime_policy or {}).get("mode") or "read_only")
    return mode == "project" and tool_id in RISKY_ACTION_TOOLS


def approval_key(tool_id: str, args: dict[str, Any] | None) -> str:
    clean_args = args or {}
    encoded = json.dumps({"tool": tool_id, "args": clean_args}, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha1(encoded.encode("utf-8")).hexdigest()[:16]
    return f"{tool_id}:{digest}"


def create_learning(session: dict, run_id: str = "", title: str = "", content: str = "") -> dict:
    ensure_workflow(session)
    run = find_run(session, run_id) if run_id else latest_run(session)
    task = find_task(session, str(run.get("task_id") or "")) if run else active_task(session)
    latest_assistant = latest_assistant_message(session)
    learning = {
        "id": next_id("learning"),
        "task_id": task.get("id") if task else "",
        "run_id": run.get("id") if run else "",
        "title": title_from_text(title or (task.get("title") if task else "") or "可复用经验"),
        "content": content.strip() or default_learning_content(task, run, latest_assistant),
        "status": "draft",
        "created_at": current_iso(),
        "updated_at": current_iso(),
    }
    session.setdefault("learnings", []).append(learning)
    if task:
        task.setdefault("learning_ids", []).append(learning["id"])
        task["updated_at"] = current_iso()
    return learning


def build_recovery_prompt(session: dict, run_id: str) -> tuple[str, str]:
    ensure_workflow(session)
    run = find_run(session, run_id)
    if run is None:
        raise ValueError("run not found")
    approvals = [
        approval
        for approval in session.get("approvals") or []
        if approval.get("run_id") == run_id and approval.get("status") == "approved"
    ]
    task = find_task(session, str(run.get("task_id") or ""))
    event_preview = "\n".join(
        f"- {event.get('type')}: {event.get('summary') or event.get('tool') or ''}"
        for event in (run.get("events") or [])[-8:]
    )
    approval_preview = "\n".join(
        f"- {approval.get('action')}: {approval.get('reason')}"
        for approval in approvals
    ) or "- 暂无已批准操作；如果仍需高风险动作，请先提出审批请求。"
    content = f"""继续执行上一次 Agent Run。

任务：{task.get('title') if task else session.get('title') or '当前对话'}
恢复来源：{run_id}
上次状态：{run.get('status')}

已批准操作：
{approval_preview}

上次关键事件：
{event_preview or '- 无记录'}

请基于当前完整上下文继续。若已批准的工具调用仍然适用，可以执行；如果计划变化或需要新的高风险动作，先提出新的审批请求。"""
    return str(run.get("model") or ""), content


def pending_approvals_for_task(session: dict, task_id: str) -> list[dict]:
    return [
        approval
        for approval in session.get("approvals") or []
        if approval.get("task_id") == task_id and approval.get("status") == "pending"
    ]


def find_task(session: dict, task_id: str) -> dict | None:
    if not task_id:
        return None
    for task in session.get("tasks") or []:
        if task.get("id") == task_id:
            return task
    return None


def find_run(session: dict, run_id: str) -> dict | None:
    if not run_id:
        return None
    for run in session.get("runs") or []:
        if run.get("id") == run_id:
            return run
    return None


def find_approval(session: dict, approval_id: str) -> dict | None:
    if not approval_id:
        return None
    for approval in session.get("approvals") or []:
        if approval.get("id") == approval_id:
            return approval
    return None


def latest_run(session: dict) -> dict | None:
    runs = session.get("runs") or []
    return runs[-1] if runs else None


def latest_user_message(session: dict) -> dict | None:
    for message in reversed(session.get("messages") or []):
        if message.get("role") == "user":
            return message
    return None


def latest_assistant_message(session: dict) -> dict | None:
    for message in reversed(session.get("messages") or []):
        if message.get("role") == "assistant" and not message.get("pending"):
            return message
    return None


def looks_like_task(text: str) -> bool:
    lowered = (text or "").lower()
    return any(keyword.lower() in lowered for keyword in TASK_KEYWORDS)


def title_from_text(text: str) -> str:
    stripped = re.sub(r"\s+", " ", text or "").strip()
    return stripped[:48] or "新任务"


def next_id(prefix: str) -> str:
    return f"{prefix}-{int(time.time() * 1000)}"


def trim_event(event: dict) -> dict:
    allowed = {
        "type",
        "tool",
        "label",
        "action",
        "args",
        "summary",
        "reason",
        "preview",
        "target_model",
        "target_label",
        "capabilities",
        "approval_key",
    }
    result = {key: event.get(key) for key in allowed if key in event}
    if isinstance(result.get("preview"), str) and len(result["preview"]) > 1600:
        result["preview"] = result["preview"][:1600] + "\n\n[truncated]"
    return result


def event_seen(run: dict, event: dict) -> bool:
    signature = (
        event.get("type"),
        event.get("tool"),
        event.get("approval_key"),
        event.get("summary"),
        event.get("preview"),
    )
    for existing in run.get("events") or []:
        existing_signature = (
            existing.get("type"),
            existing.get("tool"),
            existing.get("approval_key"),
            existing.get("summary"),
            existing.get("preview"),
        )
        if existing_signature == signature:
            return True
    return False


def default_learning_content(task: dict | None, run: dict | None, latest_assistant: dict | None) -> str:
    lines = [
        f"- 适用场景：{task.get('title') if task else '当前对话中的相似任务'}",
        f"- 推荐做法：复用本次 Agent Run 的执行路径、工具选择和验证方式。",
    ]
    if run:
        lines.append(f"- 运行记录：{run.get('id')}，状态 {run.get('status')}，事件 {run.get('event_count', 0)} 条。")
    if latest_assistant and latest_assistant.get("content"):
        lines.append(f"- 输出摘要：{title_from_text(str(latest_assistant.get('content') or ''))}")
    lines.append("- 注意事项：涉及写文件、跑命令或启动服务时，先检查审批和运行策略。")
    return "\n".join(lines)
