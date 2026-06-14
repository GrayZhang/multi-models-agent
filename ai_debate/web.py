from __future__ import annotations

import json
import base64
import binascii
import mimetypes
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from ai_debate.cli import (
    DEFAULT_DEBATES_DIR,
    PROJECT_ROOT,
    ModelCallError,
    format_process_error,
    printable_command,
    require_cli,
    slugify,
)
from ai_debate.agent_runtime import run_native_agent
from ai_debate.model_registry import (
    ModelConfig,
    all_model_statuses,
    call_api_model,
    get_model_config,
    load_model_configs,
    model_config_payload,
    model_status as registry_model_status,
    runtime_model_for_config,
    save_agent_model,
    save_api_model,
)
from ai_debate.workflow import (
    build_recovery_prompt,
    create_learning,
    create_task_from_latest_user,
    decide_approval,
    finish_run,
    record_events_from_metadata,
    record_run_event,
    start_run,
)


WEB_DIR = PROJECT_ROOT / "web"
WEB_INPUTS_DIR = PROJECT_ROOT / "web_inputs"
CHAT_DIR = PROJECT_ROOT / "chats"
MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_BYTES = 32 * 1024 * 1024
MAX_TEXT_ATTACHMENT_CHARS = 12000
MAX_IMAGE_OCR_CHARS = 12000
CONTEXT_RECENT_MESSAGES = 14
CONTEXT_OLDER_MESSAGE_CHARS = 900
CONTEXT_MAX_CHARS = 120000
JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()
CHAT_LOCK = threading.Lock()
CHAT_PROCESSES: dict[str, subprocess.Popen[str]] = {}
CHAT_STOP_REQUESTS: set[str] = set()
CHAT_ACTIVE_CALLS: dict[str, str] = {}


def json_response(handler: BaseHTTPRequestHandler, data: object, status: int = 200) -> None:
    payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def text_response(
    handler: BaseHTTPRequestHandler,
    text: str,
    status: int = 200,
    content_type: str = "text/plain; charset=utf-8",
) -> None:
    payload = text.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def bytes_response(
    handler: BaseHTTPRequestHandler,
    payload: bytes,
    status: int = 200,
    content_type: str = "application/octet-stream",
) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(payload)))
    handler.end_headers()
    handler.wfile.write(payload)


def start_sse_response(handler: BaseHTTPRequestHandler) -> None:
    handler.send_response(HTTPStatus.OK)
    handler.send_header("Content-Type", "text/event-stream; charset=utf-8")
    handler.send_header("Cache-Control", "no-cache")
    handler.send_header("Connection", "close")
    handler.end_headers()


def sse_send(handler: BaseHTTPRequestHandler, event: str, data: object) -> bool:
    payload = json.dumps(data, ensure_ascii=False)
    lines = [f"event: {event}"]
    lines.extend(f"data: {line}" for line in payload.splitlines() or [""])
    raw = ("\n".join(lines) + "\n\n").encode("utf-8")
    try:
        handler.wfile.write(raw)
        handler.wfile.flush()
        return True
    except (BrokenPipeError, ConnectionResetError):
        return False


def read_body(handler: BaseHTTPRequestHandler) -> dict:
    length = int(handler.headers.get("Content-Length", "0"))
    if length <= 0:
        return {}
    raw = handler.rfile.read(length).decode("utf-8")
    return json.loads(raw)


def safe_task_path(path_value: str) -> Path:
    task_path = Path(unquote(path_value)).expanduser().resolve()
    debates_root = DEFAULT_DEBATES_DIR.resolve()
    if debates_root not in task_path.parents and task_path != debates_root:
        raise ValueError("task path must be under debates/")
    return task_path


def start_job(payload: dict) -> dict:
    markdown = (payload.get("markdown") or "").strip()
    if not markdown:
        raise ValueError("markdown is required")

    mode = payload.get("mode") or "general"
    rounds = int(payload.get("rounds") or 1)
    primary = payload.get("primary") or "codex"
    critic = payload.get("critic") or "claude"
    judge = payload.get("judge") or "codex"
    title = payload.get("title") or first_heading(markdown) or "web-run"
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    job_id = f"{timestamp}-{slugify(title, 'web-run')}"

    WEB_INPUTS_DIR.mkdir(exist_ok=True)
    input_path = WEB_INPUTS_DIR / f"{job_id}.md"
    input_path.write_text(markdown + "\n", encoding="utf-8")

    job = {
        "id": job_id,
        "status": "running",
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": mode,
        "rounds": rounds,
        "primary": primary,
        "critic": critic,
        "judge": judge,
        "input_path": str(input_path),
        "task_dir": "",
        "final_path": "",
        "returncode": None,
        "logs": [],
    }
    with JOBS_LOCK:
        JOBS[job_id] = job

    thread = threading.Thread(
        target=run_job,
        args=(job_id, input_path, mode, rounds, primary, critic, judge, title),
        daemon=True,
    )
    thread.start()
    return public_job(job)


def first_heading(markdown: str) -> str:
    for line in markdown.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            return stripped.lstrip("#").strip()
    return ""


def run_job(
    job_id: str,
    input_path: Path,
    mode: str,
    rounds: int,
    primary: str,
    critic: str,
    judge: str,
    title: str,
) -> None:
    cmd = [
        str(PROJECT_ROOT / "ai-debate"),
        "run",
        str(input_path),
        "--mode",
        mode,
        "--rounds",
        str(rounds),
        "--primary",
        primary,
        "--critic",
        critic,
        "--judge",
        judge,
        "--slug",
        slugify(title, "web-run"),
    ]
    append_log(job_id, "$ " + " ".join(cmd))
    proc = subprocess.Popen(
        cmd,
        cwd=PROJECT_ROOT,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=1,
    )
    set_job(job_id, process=proc)
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.rstrip()
        append_log(job_id, line)
        task_match = re.search(r"已创建任务：(.+)$", line)
        if task_match:
            set_job(job_id, task_dir=task_match.group(1).strip())
        final_match = re.search(r"(?:完成|已生成 final\.md)：(.+final\.md)$", line)
        if final_match:
            set_job(job_id, final_path=final_match.group(1).strip())

    returncode = proc.wait()
    final_path = get_job(job_id).get("final_path") or infer_final_path(job_id)
    status = "completed" if returncode == 0 and final_path else "failed"
    set_job(
        job_id,
        status=status,
        returncode=returncode,
        final_path=final_path or "",
        finished_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        process=None,
    )


def infer_final_path(job_id: str) -> str:
    task_dir = get_job(job_id).get("task_dir")
    if not task_dir:
        return ""
    final_path = Path(task_dir) / "final.md"
    return str(final_path) if final_path.exists() else ""


def append_log(job_id: str, line: str) -> None:
    with JOBS_LOCK:
        job = JOBS[job_id]
        job["logs"].append({"time": time.time(), "line": line})


def set_job(job_id: str, **updates: object) -> None:
    with JOBS_LOCK:
        JOBS[job_id].update(updates)


def get_job(job_id: str) -> dict:
    with JOBS_LOCK:
        return dict(JOBS[job_id])


def public_job(job: dict) -> dict:
    result = {key: value for key, value in job.items() if key != "process"}
    result["final_exists"] = bool(result.get("final_path") and Path(result["final_path"]).exists())
    if len(result.get("logs", [])) > 600:
        result["logs"] = result["logs"][-600:]
    return result


def list_tasks(limit: int = 30) -> list[dict]:
    if not DEFAULT_DEBATES_DIR.exists():
        return []
    tasks = []
    for task_dir in sorted(DEFAULT_DEBATES_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not task_dir.is_dir():
            continue
        trace_path = task_dir / "trace.json"
        final_path = task_dir / "final.md"
        item = {
            "name": task_dir.name,
            "path": str(task_dir),
            "updated_at": datetime.fromtimestamp(task_dir.stat().st_mtime).isoformat(timespec="seconds"),
            "final_exists": final_path.exists(),
            "status": "unknown",
            "mode": "",
        }
        if trace_path.exists():
            try:
                trace = json.loads(trace_path.read_text(encoding="utf-8"))
                item["status"] = trace.get("status", "unknown")
                item["mode"] = trace.get("mode", "")
            except json.JSONDecodeError:
                item["status"] = "broken-trace"
        tasks.append(item)
        if len(tasks) >= limit:
            break
    return tasks


def model_statuses() -> dict:
    return all_model_statuses()


def current_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def safe_chat_id(chat_id: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._\-\u4e00-\u9fff]+", chat_id or ""):
        raise ValueError("invalid chat id")
    return chat_id


def chat_session_dir(chat_id: str) -> Path:
    chat_id = safe_chat_id(unquote(chat_id))
    path = (CHAT_DIR / chat_id).resolve()
    if CHAT_DIR.resolve() not in path.parents:
        raise ValueError("chat path must be under chats/")
    return path


def chat_json_path(chat_id: str) -> Path:
    return chat_session_dir(chat_id) / "conversation.json"


def chat_attachments_dir(chat_id: str) -> Path:
    path = chat_session_dir(chat_id) / "attachments"
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_attachment_name(filename: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._\-\u4e00-\u9fff]+", filename or ""):
        raise ValueError("invalid attachment name")
    return filename


def attachment_path(chat_id: str, filename: str) -> Path:
    filename = safe_attachment_name(unquote(filename))
    path = (chat_attachments_dir(chat_id) / filename).resolve()
    if chat_attachments_dir(chat_id).resolve() not in path.parents:
        raise ValueError("attachment path must be under chat attachments/")
    return path


def save_chat(session: dict) -> None:
    session_dir = chat_session_dir(session["id"])
    session_dir.mkdir(parents=True, exist_ok=True)
    chat_json_path(session["id"]).write_text(
        json.dumps(session, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_chat(chat_id: str) -> dict:
    path = chat_json_path(chat_id)
    if not path.exists():
        raise ValueError("chat not found")
    return json.loads(path.read_text(encoding="utf-8"))


def public_chat(session: dict, include_messages: bool = True) -> dict:
    result = dict(session)
    if not include_messages:
        result.pop("messages", None)
        result["message_count"] = len(session.get("messages", []))
    return result


def list_chat_sessions(limit: int = 50) -> list[dict]:
    if not CHAT_DIR.exists():
        return []
    sessions: list[dict] = []
    for path in sorted(CHAT_DIR.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_dir():
            continue
        json_path = path / "conversation.json"
        if not json_path.exists():
            continue
        try:
            sessions.append(public_chat(json.loads(json_path.read_text(encoding="utf-8")), include_messages=False))
        except json.JSONDecodeError:
            continue
        if len(sessions) >= limit:
            break
    return sessions


def new_message(role: str, content: str, model: str = "") -> dict:
    return {
        "id": f"m-{int(time.time() * 1000)}",
        "role": role,
        "model": model,
        "content": content,
        "created_at": current_iso(),
    }


def text_attachment_ext(filename: str) -> bool:
    return Path(filename).suffix.lower() in {
        ".txt",
        ".md",
        ".markdown",
        ".json",
        ".csv",
        ".tsv",
        ".html",
        ".htm",
        ".css",
        ".js",
        ".jsx",
        ".ts",
        ".tsx",
        ".py",
        ".rb",
        ".go",
        ".rs",
        ".java",
        ".c",
        ".cpp",
        ".h",
        ".hpp",
        ".sql",
        ".xml",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".log",
    }


def decode_attachment_data(value: str) -> bytes:
    if "," in value and value.split(",", 1)[0].startswith("data:"):
        value = value.split(",", 1)[1]
    try:
        return base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("invalid attachment data") from exc


def extract_image_text(path: Path) -> tuple[str, str, str]:
    swift = shutil.which("swift")
    script = PROJECT_ROOT / "scripts" / "ocr_image.swift"
    if swift and script.exists():
        try:
            result = subprocess.run(
                [swift, str(script), str(path)],
                text=True,
                capture_output=True,
                timeout=60,
                cwd=PROJECT_ROOT,
            )
            if result.returncode == 0:
                return result.stdout.strip()[:MAX_IMAGE_OCR_CHARS], "macos-vision", ""
            swift_error = (result.stderr or result.stdout or "").strip()
        except subprocess.TimeoutExpired:
            swift_error = "macos-vision OCR timed out"
        except OSError as exc:
            swift_error = str(exc)
    else:
        swift_error = "swift OCR script unavailable"

    tesseract = shutil.which("tesseract")
    if tesseract:
        try:
            result = subprocess.run(
                [tesseract, str(path), "stdout", "-l", "eng"],
                text=True,
                capture_output=True,
                timeout=30,
                cwd=PROJECT_ROOT,
            )
            if result.returncode == 0:
                return result.stdout.strip()[:MAX_IMAGE_OCR_CHARS], "tesseract-eng", swift_error
            return "", "tesseract-eng", (result.stderr or result.stdout or swift_error).strip()
        except subprocess.TimeoutExpired:
            return "", "tesseract-eng", "tesseract OCR timed out"
        except OSError as exc:
            return "", "tesseract-eng", str(exc)

    return "", "", swift_error


def save_message_attachments(chat_id: str, raw_attachments: list[dict]) -> list[dict]:
    attachments: list[dict] = []
    if len(raw_attachments) > 8:
        raise ValueError("too many attachments")

    total_size = 0
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    for index, item in enumerate(raw_attachments, start=1):
        original_name = Path(str(item.get("name") or f"attachment-{index}")).name
        content_type = str(item.get("type") or mimetypes.guess_type(original_name)[0] or "application/octet-stream")
        data = decode_attachment_data(str(item.get("data") or ""))
        if not data:
            raise ValueError(f"attachment is empty: {original_name}")
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise ValueError(f"attachment too large: {original_name}")
        total_size += len(data)
        if total_size > MAX_TOTAL_ATTACHMENT_BYTES:
            raise ValueError("attachments are too large")

        stem = slugify(Path(original_name).stem, f"file-{index}")
        suffix = re.sub(r"[^A-Za-z0-9.]", "", Path(original_name).suffix.lower())[:16]
        stored_name = f"{timestamp}-{index:02d}-{stem}{suffix}"
        path = attachment_path(chat_id, stored_name)
        path.write_bytes(data)

        attachment = {
            "name": original_name,
            "stored_name": stored_name,
            "path": str(path),
            "url": f"/api/chat/session/{chat_id}/attachment/{stored_name}",
            "type": content_type,
            "size": len(data),
        }
        if content_type.startswith("text/") or text_attachment_ext(original_name):
            decoded_text = data.decode("utf-8", errors="replace")
            attachment["text_preview"] = decoded_text[:MAX_TEXT_ATTACHMENT_CHARS]
            attachment["text_truncated"] = len(decoded_text) > MAX_TEXT_ATTACHMENT_CHARS
        elif content_type.startswith("image/"):
            ocr_text, ocr_engine, ocr_error = extract_image_text(path)
            attachment["ocr_engine"] = ocr_engine
            attachment["ocr_text"] = ocr_text
            attachment["ocr_truncated"] = len(ocr_text) >= MAX_IMAGE_OCR_CHARS
            if ocr_error:
                attachment["ocr_error"] = ocr_error
        attachments.append(attachment)
    return attachments


def attachment_context(attachment: dict) -> str:
    lines = [
        f"文件名：{attachment.get('name', '')}",
        f"类型：{attachment.get('type', '')}",
        f"大小：{attachment.get('size', 0)} bytes",
        f"本地路径：{attachment.get('path', '')}",
    ]
    if attachment.get("text_preview") is not None:
        suffix = "\n\n内容已截断。" if attachment.get("text_truncated") else ""
        lines.append(f"文本内容预览：\n```text\n{attachment['text_preview']}\n```{suffix}")
    elif str(attachment.get("type", "")).startswith("image/"):
        if attachment.get("ocr_text"):
            suffix = "\n\nOCR 内容已截断。" if attachment.get("ocr_truncated") else ""
            lines.append(
                f"图片 OCR 识别文本（{attachment.get('ocr_engine') or 'unknown'}）：\n"
                f"```text\n{attachment['ocr_text']}\n```{suffix}"
            )
        else:
            lines.append("图片说明：OCR 未识别到可用文字；当前上下文只包含图片路径和元数据。")
            if attachment.get("ocr_error"):
                lines.append(f"OCR 错误：{attachment['ocr_error']}")
    else:
        lines.append("文件说明：当前上下文只包含文件路径和元数据；非文本内容没有自动展开。")
    return "\n".join(lines)


def create_chat_session(title: str = "") -> dict:
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    clean_title = title.strip() or "new chat"
    base_id = f"{timestamp}-{slugify(clean_title, 'chat')}"
    chat_id = base_id
    for index in range(2, 100):
        if not chat_session_dir(chat_id).exists():
            break
        chat_id = f"{base_id}-{index}"
    session = {
        "id": chat_id,
        "title": clean_title,
        "created_at": current_iso(),
        "updated_at": current_iso(),
        "status": "idle",
        "messages": [],
    }
    save_chat(session)
    return session


def title_from_message(content: str) -> str:
    for line in content.splitlines():
        stripped = line.strip(" #\t")
        if stripped:
            return stripped[:48]
    return "new chat"


def prompt_role(message: dict) -> str:
    if message.get("role") == "user":
        return "用户"
    if message.get("role") == "assistant":
        return f"模型 {message.get('model') or 'assistant'}"
    if message.get("role") == "error":
        return "系统错误"
    return message.get("role", "unknown")


def format_chat_message(index: int, message: dict) -> str:
    role = prompt_role(message)
    content = (message.get("content") or "").strip()
    reasoning_summary = (message.get("reasoning_summary") or "").strip()
    reasoning_block = ""
    if reasoning_summary:
        reasoning_block = f"\n\n## 公开思路摘要\n\n{reasoning_summary}"
    attachments = message.get("attachments") or []
    attachment_block = ""
    if attachments:
        rendered = "\n\n".join(
            f"### 附件 {item_index:02d}\n\n{attachment_context(attachment)}"
            for item_index, attachment in enumerate(attachments, start=1)
        )
        attachment_block = f"\n\n## 本条消息附件\n\n{rendered}"
    return f"## Message {index:02d} - {role}\n\n{content or '(empty)'}{reasoning_block}{attachment_block}"


def truncate_text(value: str, limit: int) -> str:
    text = (value or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + f"\n\n...[已压缩，原文约 {len(text)} 字]"


def compact_attachment_line(attachment: dict) -> str:
    parts = [
        attachment.get("name", "附件"),
        attachment.get("type", "unknown"),
        f"{attachment.get('size', 0)} bytes",
    ]
    if attachment.get("text_preview") is not None:
        parts.append("含文本预览")
    elif attachment.get("ocr_text"):
        parts.append("含图片 OCR")
    elif str(attachment.get("type", "")).startswith("image/"):
        parts.append("图片未识别到可用 OCR")
    return " / ".join(str(part) for part in parts if part)


def compact_chat_message(index: int, message: dict) -> str:
    role = prompt_role(message)
    content = truncate_text(message.get("content") or "", CONTEXT_OLDER_MESSAGE_CHARS)
    summary = truncate_text(message.get("reasoning_summary") or "", 360)
    attachments = message.get("attachments") or []
    lines = [f"## Message {index:02d} - {role}（压缩）", "", content or "(empty)"]
    if summary:
        lines.extend(["", f"公开思路摘要：{summary}"])
    if attachments:
        rendered = "\n".join(f"- {compact_attachment_line(item)}" for item in attachments)
        lines.extend(["", "附件摘要：", rendered])
    return "\n".join(lines)


def build_context_sections(messages: list[dict]) -> tuple[list[str], dict]:
    filtered = [
        message
        for message in messages
        if message.get("role") in {"user", "assistant", "error"} and not message.get("pending")
    ]
    recent_count = min(CONTEXT_RECENT_MESSAGES, len(filtered))
    older = filtered[:-recent_count] if recent_count else filtered
    recent = filtered[-recent_count:] if recent_count else []
    sections: list[str] = []
    if older:
        sections.append(
            "## 早期对话压缩记录\n\n"
            "以下消息为压缩摘要，用于保留长期上下文。最近消息会在后面保留更完整原文。\n\n"
            + "\n\n---\n\n".join(compact_chat_message(index, message) for index, message in enumerate(older, start=1))
        )
    if recent:
        start_index = len(older) + 1
        sections.append(
            "## 最近对话原文\n\n"
            + "\n\n---\n\n".join(
                format_chat_message(index, message)
                for index, message in enumerate(recent, start=start_index)
            )
        )
    meta = {
        "total_messages": len(filtered),
        "compressed_messages": len(older),
        "recent_messages": len(recent),
    }
    return sections, meta


def fit_context_text(sections: list[str]) -> str:
    text = "\n\n---\n\n".join(section for section in sections if section.strip()).strip()
    if len(text) <= CONTEXT_MAX_CHARS:
        return text
    return (
        text[-CONTEXT_MAX_CHARS:].lstrip()
        + f"\n\n[系统提示：历史上下文过长，已保留最后约 {CONTEXT_MAX_CHARS} 字。]"
    )


def build_chat_prompt(session: dict, model: str) -> str:
    context_sections, context_meta = build_context_sections(session.get("messages", []))
    history = fit_context_text(context_sections)
    return f"""你正在一个多模型手动聊天界面中。

当前需要回复的模型：{model}

你能看到完整对话历史，包括用户消息，以及 Codex、Claude 或其他模型之前的回复。

规则：
- 基于完整历史和最后一条用户消息回复。
- 如果用户要求审稿、反驳、修订或补充，请直接执行。
- 可以评价其他模型之前的回复，但要指出具体依据。
- 如果历史信息不足，明确说明缺少什么。
- 需要核对近期事实、新闻、官网资料或 URL 时，优先使用当前模型可用的联网搜索/抓取工具；如果当前模型没有联网工具，必须说明无法联网验证。
- 如果用户询问图片内容，优先使用附件中的“图片 OCR 识别文本”总结；OCR 不足以判断画面时再说明局限。
- 可以在只读范围内读取本会话附件路径中的文件；不要修改文件或控制浏览器。
- 不要输出隐藏思考链。只输出一段简短、可公开的“思路摘要”，用于说明判断依据和不确定点。

输出格式必须严格如下：
<reasoning_summary>
用 3-6 条要点说明你的公开思路摘要：你依据了哪些信息、做了哪些判断、哪里不确定。不要写隐藏思考链或逐步内心推理。
</reasoning_summary>
<answer>
本轮正式回复正文。
</answer>

完整对话历史：

上下文统计：总消息 {context_meta['total_messages']} 条；压缩早期消息 {context_meta['compressed_messages']} 条；完整保留最近消息 {context_meta['recent_messages']} 条。

{history}
""".strip() + "\n"


def split_assistant_response(raw_text: str) -> tuple[str, str]:
    text = raw_text.strip()
    summary_match = re.search(r"(?is)<reasoning_summary>\s*(.*?)\s*</reasoning_summary>", text)
    answer_match = re.search(r"(?is)<answer>\s*(.*?)\s*</answer>", text)
    if not summary_match or not answer_match:
        return "", text
    summary = summary_match.group(1).strip()
    answer = answer_match.group(1).strip()
    return summary, answer or text


def visible_stream_text(raw_text: str) -> str:
    text = raw_text or ""
    answer_match = re.search(r"(?is)<answer>\s*(.*)", text)
    if answer_match:
        answer = re.sub(r"(?is)</answer>.*$", "", answer_match.group(1)).strip()
        return answer or "正在整理回复..."
    if re.search(r"(?is)<reasoning_summary>", text):
        return "正在整理回复..."
    cleaned = re.sub(r"(?is)</?reasoning_summary>|</?answer>", "", text).strip()
    return cleaned or "正在生成..."


class ChatCallStopped(RuntimeError):
    """Raised when the user stops an in-flight chat response."""


def run_model_cancellable(
    chat_id: str,
    config: ModelConfig,
    prompt: str,
    output_path: Path,
    task_dir: Path,
    timeout: int,
    on_delta=None,
    on_event=None,
    session: dict | None = None,
    runtime_policy_override: dict | None = None,
) -> dict:
    if config.type == "agent":
        return run_agent_model_cancellable(
            chat_id,
            config,
            prompt,
            output_path,
            task_dir,
            timeout,
            on_delta=on_delta,
            on_event=on_event,
            session=session,
            runtime_policy_override=runtime_policy_override,
        )
    if config.type == "cli":
        return run_cli_model_cancellable(chat_id, config, prompt, output_path, task_dir, timeout, on_delta)
    if config.type == "api":
        return run_api_model_cancellable(chat_id, config, prompt, output_path, timeout, on_delta)
    raise ModelCallError(f"模型 {config.id} 暂不支持类型：{config.type}")


def select_agent_delegate_model(agent_config: ModelConfig, base_config: ModelConfig, capability_needs: list[str]) -> dict | None:
    required = set(capability_needs or [])
    if not required:
        return None

    candidates: list[tuple[tuple[int, int, str], dict]] = []
    for candidate in load_model_configs(include_disabled=False):
        if candidate.type == "agent" or candidate.id == agent_config.id:
            continue
        capabilities = set(candidate.capabilities or [])
        if not required.issubset(capabilities):
            continue
        status = registry_model_status(candidate, smoke=False)
        if not (status.get("ready") or status.get("online")):
            continue
        priority = (
            0 if candidate.id == base_config.id else 1,
            0 if candidate.type == "cli" else 1,
            candidate.label.lower(),
        )
        candidates.append(
            (
                priority,
                {
                    "id": candidate.id,
                    "label": candidate.label,
                    "type": candidate.type,
                    "capabilities": candidate.capabilities,
                    "runtime_model": status.get("runtime_model") or candidate.model or candidate.id,
                    "status": status.get("status"),
                },
            )
        )

    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return candidates[0][1]


def run_agent_model_cancellable(
    chat_id: str,
    config: ModelConfig,
    prompt: str,
    output_path: Path,
    task_dir: Path,
    timeout: int,
    on_delta=None,
    on_event=None,
    session: dict | None = None,
    runtime_policy_override: dict | None = None,
) -> dict:
    if not config.base_model:
        raise ModelCallError(f"Agent {config.id} 缺少 base_model。")
    base_config = get_model_config(config.base_model)
    if not base_config:
        raise ModelCallError(f"Agent {config.id} 的 base_model 不可用：{config.base_model}")
    if base_config.type == "agent":
        raise ModelCallError("Agent 的 base_model 不能是另一个 Agent。")

    with CHAT_LOCK:
        CHAT_ACTIVE_CALLS[chat_id] = config.id

    agent_session = session or load_chat(chat_id)
    base_output_path = output_path.with_suffix(output_path.suffix + f".{slugify(config.base_model, 'base')}.tmp")

    def run_base_model(base_prompt: str, base_on_delta=None) -> tuple[str, dict]:
        metadata = run_model_cancellable(
            chat_id,
            base_config,
            base_prompt,
            base_output_path,
            task_dir,
            timeout,
            on_delta=base_on_delta,
            session=agent_session,
        )
        if not base_output_path.exists():
            raise ModelCallError(f"Agent {config.id} 的 base_model 没有生成输出。")
        return base_output_path.read_text(encoding="utf-8").strip(), metadata

    def select_delegate_model(capability_needs: list[str], _agent_config: ModelConfig, _tool_results: list[dict]) -> dict | None:
        return select_agent_delegate_model(config, base_config, capability_needs)

    def run_delegate_model(delegate_prompt: str, delegate: dict, delegate_on_delta=None) -> tuple[str, dict]:
        delegate_id = str(delegate.get("id") or "").strip()
        delegate_config = get_model_config(delegate_id)
        if not delegate_config:
            raise ModelCallError(f"委托模型不可用：{delegate_id}")
        if delegate_config.type == "agent":
            raise ModelCallError("不能把 Agent 委托给另一个 Agent。")
        delegate_output_path = output_path.with_name(
            f"{output_path.name}.delegate-{slugify(delegate_config.id, 'model')}.tmp"
        )
        try:
            metadata = run_model_cancellable(
                chat_id,
                delegate_config,
                delegate_prompt,
                delegate_output_path,
                task_dir,
                timeout,
                on_delta=delegate_on_delta,
                session=agent_session,
            )
            if not delegate_output_path.exists():
                raise ModelCallError(f"委托模型 {delegate_config.id} 没有生成输出。")
            return delegate_output_path.read_text(encoding="utf-8").strip(), metadata
        finally:
            delegate_output_path.unlink(missing_ok=True)

    try:
        raw_text, metadata = run_native_agent(
            config,
            agent_session,
            prompt,
            run_base_model,
            on_delta=on_delta,
            on_event=on_event,
            select_delegate_model=select_delegate_model,
            run_delegate_model=run_delegate_model,
            runtime_policy_override=runtime_policy_override,
        )
    finally:
        base_output_path.unlink(missing_ok=True)
        with CHAT_LOCK:
            CHAT_ACTIVE_CALLS.pop(chat_id, None)

    with CHAT_LOCK:
        stopped = chat_id in CHAT_STOP_REQUESTS
        CHAT_STOP_REQUESTS.discard(chat_id)
    if stopped:
        raise ChatCallStopped(f"{config.id} generation stopped")
    if not raw_text.strip():
        raise ModelCallError(f"Agent {config.id} 返回为空。")
    output_path.write_text(raw_text.strip() + "\n", encoding="utf-8")
    return metadata


def run_cli_model_cancellable(
    chat_id: str,
    config: ModelConfig,
    prompt: str,
    output_path: Path,
    task_dir: Path,
    timeout: int,
    on_delta=None,
) -> dict:
    command = config.command or config.id
    require_cli(command)
    runtime_model, _source = runtime_model_for_config(config)
    if command == "codex":
        return run_codex_cli_cancellable(chat_id, runtime_model, prompt, output_path, task_dir, timeout, on_delta)
    if command == "claude":
        return run_claude_cli_cancellable(chat_id, runtime_model, prompt, output_path, task_dir, timeout, config.tools, on_delta)
    raise ModelCallError(f"CLI 模型 {config.id} 暂不支持命令：{command}")


def run_codex_cli_cancellable(
    chat_id: str,
    runtime_model: str,
    prompt: str,
    output_path: Path,
    task_dir: Path,
    timeout: int,
    on_delta=None,
) -> dict:
    tmp_output = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp_output.unlink(missing_ok=True)
    cmd = [
        "codex",
        "exec",
    ]
    if on_delta:
        cmd.append("--json")
    if runtime_model:
        cmd.extend(["--model", runtime_model])
    cmd.extend(
        [
            "--skip-git-repo-check",
            "--ephemeral",
            "--sandbox",
            "read-only",
            "--cd",
            str(task_dir),
            "--output-last-message",
            str(tmp_output),
            "-",
        ]
    )
    streamed = {"seen": False}
    parser_state: dict = {}

    def handle_line(line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        delta = extract_codex_stream_delta(event, parser_state)
        if delta:
            streamed["seen"] = True
            on_delta(delta)

    if on_delta:
        result = run_process_streaming(chat_id, "codex", cmd, prompt, task_dir, timeout, handle_line)
    else:
        result = run_process_cancellable(chat_id, "codex", cmd, prompt, task_dir, timeout)
    if result.returncode != 0:
        tmp_output.unlink(missing_ok=True)
        raise ModelCallError(format_process_error("codex", result))
    if tmp_output.exists() and tmp_output.read_text(encoding="utf-8").strip():
        output = tmp_output.read_text(encoding="utf-8").strip()
    else:
        output = result.stdout.strip()
    tmp_output.unlink(missing_ok=True)
    if not output:
        raise ModelCallError("codex 返回为空。")
    if on_delta and not streamed["seen"]:
        on_delta(output)
    output_path.write_text(output + "\n", encoding="utf-8")
    return {
        "adapter": "codex_exec",
        "command": printable_command(cmd),
        "stdout_tail": tail_text(result.stdout),
        "stderr_tail": tail_text(result.stderr),
    }


def run_claude_cli_cancellable(
    chat_id: str,
    runtime_model: str,
    prompt: str,
    output_path: Path,
    task_dir: Path,
    timeout: int,
    tools: list[str] | None = None,
    on_delta=None,
) -> dict:
    cmd = [
        "claude",
        "-p",
        "--output-format",
        "stream-json" if on_delta else "text",
        "--no-session-persistence",
        "--permission-mode",
        "dontAsk",
    ]
    if on_delta:
        cmd.append("--include-partial-messages")
    if tools:
        cmd.append(f"--allowedTools={','.join(tools)}")
    if runtime_model:
        cmd.extend(["--model", runtime_model])
    streamed = {"seen": False}
    parser_state: dict = {}

    def handle_line(line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        extract_claude_stream_result(event, parser_state)
        delta = extract_claude_stream_delta(event, parser_state)
        if delta:
            streamed["seen"] = True
            on_delta(delta)

    if on_delta:
        result = run_process_streaming(chat_id, "claude", cmd, prompt, task_dir, timeout, handle_line)
    else:
        result = run_process_cancellable(chat_id, "claude", cmd, prompt, task_dir, timeout)
    if result.returncode != 0:
        raise ModelCallError(format_process_error("claude", result))
    output = (parser_state.get("result") or parser_state.get("claude_message") or result.stdout).strip()
    if not output:
        raise ModelCallError("claude 返回为空。")
    if on_delta and not streamed["seen"]:
        on_delta(output)
    output_path.write_text(output + "\n", encoding="utf-8")
    return {
        "adapter": "claude_stream_json" if on_delta else "claude_print",
        "command": printable_command(cmd),
        "stdout_tail": tail_text(result.stdout),
        "stderr_tail": tail_text(result.stderr),
    }


def run_api_model_cancellable(
    chat_id: str,
    config: ModelConfig,
    prompt: str,
    output_path: Path,
    timeout: int,
    on_delta=None,
) -> dict:
    with CHAT_LOCK:
        CHAT_ACTIVE_CALLS[chat_id] = config.id
    try:
        output, metadata = call_api_model(config, prompt, timeout=timeout)
    finally:
        with CHAT_LOCK:
            CHAT_ACTIVE_CALLS.pop(chat_id, None)

    with CHAT_LOCK:
        stopped = chat_id in CHAT_STOP_REQUESTS
        CHAT_STOP_REQUESTS.discard(chat_id)
    if stopped:
        raise ChatCallStopped(f"{config.id} generation stopped")
    if not output.strip():
        raise ModelCallError(f"{config.id} 返回为空。")
    if on_delta:
        on_delta(output.strip())
    output_path.write_text(output.strip() + "\n", encoding="utf-8")
    runtime_model, runtime_model_source = runtime_model_for_config(config)
    metadata.update(
        {
            "model_id": config.id,
            "runtime_model": runtime_model,
            "runtime_model_source": runtime_model_source,
        }
    )
    return metadata


def run_process_cancellable(
    chat_id: str,
    name: str,
    cmd: list[str],
    prompt: str,
    cwd: Path,
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    with CHAT_LOCK:
        CHAT_PROCESSES[chat_id] = proc
    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        terminate_process(proc)
        raise
    finally:
        with CHAT_LOCK:
            CHAT_PROCESSES.pop(chat_id, None)

    with CHAT_LOCK:
        stopped = chat_id in CHAT_STOP_REQUESTS
        CHAT_STOP_REQUESTS.discard(chat_id)
    if stopped:
        raise ChatCallStopped(f"{name} generation stopped")
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout or "", stderr or "")


def run_process_streaming(
    chat_id: str,
    name: str,
    cmd: list[str],
    prompt: str,
    cwd: Path,
    timeout: int,
    on_stdout_line,
) -> subprocess.CompletedProcess[str]:
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        text=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=1,
    )
    output_queue: queue.Queue[tuple[str, str | None]] = queue.Queue()
    stdout_parts: list[str] = []
    stderr_parts: list[str] = []

    def read_pipe(pipe, source: str) -> None:
        try:
            for line in pipe:
                output_queue.put((source, line))
        finally:
            output_queue.put((source, None))

    with CHAT_LOCK:
        CHAT_PROCESSES[chat_id] = proc
    assert proc.stdout is not None
    assert proc.stderr is not None
    stdout_thread = threading.Thread(target=read_pipe, args=(proc.stdout, "stdout"), daemon=True)
    stderr_thread = threading.Thread(target=read_pipe, args=(proc.stderr, "stderr"), daemon=True)
    stdout_thread.start()
    stderr_thread.start()

    try:
        assert proc.stdin is not None
        proc.stdin.write(prompt)
        proc.stdin.close()
        started = time.monotonic()
        stdout_open = True
        stderr_open = True
        while stdout_open or stderr_open or proc.poll() is None:
            if time.monotonic() - started > timeout:
                terminate_process(proc)
                raise subprocess.TimeoutExpired(cmd, timeout, output="".join(stdout_parts), stderr="".join(stderr_parts))
            with CHAT_LOCK:
                stopped = chat_id in CHAT_STOP_REQUESTS
                if stopped:
                    CHAT_STOP_REQUESTS.discard(chat_id)
            if stopped:
                terminate_process(proc)
                raise ChatCallStopped(f"{name} generation stopped")

            try:
                source, line = output_queue.get(timeout=0.1)
            except queue.Empty:
                continue
            if line is None:
                if source == "stdout":
                    stdout_open = False
                else:
                    stderr_open = False
                continue
            if source == "stdout":
                stdout_parts.append(line)
                on_stdout_line(line)
            else:
                stderr_parts.append(line)
    finally:
        with CHAT_LOCK:
            CHAT_PROCESSES.pop(chat_id, None)

    with CHAT_LOCK:
        stopped = chat_id in CHAT_STOP_REQUESTS
        CHAT_STOP_REQUESTS.discard(chat_id)
    if stopped:
        raise ChatCallStopped(f"{name} generation stopped")

    returncode = proc.wait(timeout=1)
    return subprocess.CompletedProcess(cmd, returncode, "".join(stdout_parts), "".join(stderr_parts))


def text_from_stream_value(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts: list[str] = []
        for item in value:
            text = text_from_stream_value(item)
            if text:
                parts.append(text)
        return "".join(parts)
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        if isinstance(value.get("content"), (str, list, dict)):
            return text_from_stream_value(value["content"])
        if isinstance(value.get("message"), str):
            return value["message"]
    return ""


def delta_from_full_text(state: dict, key: str, text: str) -> str:
    if not text:
        return ""
    previous = state.get(key, "")
    state[key] = text
    if previous and text.startswith(previous):
        return text[len(previous):]
    if text == previous:
        return ""
    return text


def extract_claude_stream_delta(event: dict, state: dict) -> str:
    event_type = str(event.get("type") or "")
    if event_type == "content_block_delta":
        delta = event.get("delta") or {}
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            return delta["text"]
    if event_type == "assistant" and isinstance(event.get("message"), dict):
        message = event["message"]
        text = text_from_stream_value(message.get("content"))
        return delta_from_full_text(state, "claude_message", text)
    if event_type == "message_delta" and isinstance(event.get("delta"), dict):
        return text_from_stream_value(event["delta"])
    return ""


def extract_claude_stream_result(event: dict, state: dict) -> None:
    if event.get("type") == "result" and isinstance(event.get("result"), str):
        state["result"] = event["result"]


def extract_codex_stream_delta(event: dict, state: dict) -> str:
    event_type = str(event.get("type") or event.get("event") or "")
    lower_type = event_type.lower()

    if "delta" in lower_type:
        for key in ("delta", "text", "content", "message"):
            text = text_from_stream_value(event.get(key))
            if text:
                return text
        item = event.get("item")
        if isinstance(item, dict):
            text = text_from_stream_value(item.get("delta") or item.get("text") or item.get("content"))
            if text:
                return text

    if "assistant" in lower_type or "agent_message" in lower_type:
        for key in ("text", "content", "message"):
            text = text_from_stream_value(event.get(key))
            if text:
                return delta_from_full_text(state, "codex_message", text)

    item = event.get("item")
    if isinstance(item, dict):
        item_type = str(item.get("type") or item.get("role") or "").lower()
        if "assistant" in item_type or "agent_message" in item_type:
            text = text_from_stream_value(item.get("text") or item.get("content") or item.get("message"))
            if text:
                return delta_from_full_text(state, "codex_item", text)

    msg = event.get("msg")
    if isinstance(msg, dict):
        msg_type = str(msg.get("type") or msg.get("role") or "").lower()
        if "assistant" in msg_type or "agent_message" in msg_type:
            text = text_from_stream_value(msg.get("text") or msg.get("content") or msg.get("message"))
            if text:
                return delta_from_full_text(state, "codex_msg", text)

    return ""


def terminate_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)


def tail_text(text: str, limit: int = 1200) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[-limit:]


def stop_chat_message(chat_id: str) -> dict:
    with CHAT_LOCK:
        session = load_chat(chat_id)
        proc = CHAT_PROCESSES.get(chat_id)
        active = session.get("status") == "running" or chat_id in CHAT_ACTIVE_CALLS
        if active:
            CHAT_STOP_REQUESTS.add(chat_id)

    if proc and proc.poll() is None:
        terminate_process(proc)

    with CHAT_LOCK:
        session = load_chat(chat_id)
        session["status"] = "idle"
        stopped_model = session.pop("active_model", "")
        if active:
            append_or_replace_pending(
                session,
                new_message("status", f"已停止 {stopped_model or '当前模型'} 的当前回复。", stopped_model),
            )
        else:
            status_message = new_message("status", "当前没有正在运行的回复，已恢复为空闲状态。", stopped_model)
            session["messages"].append(status_message)
        session["updated_at"] = current_iso()
        save_chat(session)
        return public_chat(session)


def replace_pending_message(session: dict, replacement: dict) -> bool:
    messages = session.get("messages") or []
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("pending"):
            messages[index] = replacement
            return True
    return False


def append_or_replace_pending(session: dict, replacement: dict) -> None:
    if not replace_pending_message(session, replacement):
        session.setdefault("messages", []).append(replacement)


def update_pending_message_content(session: dict, content: str) -> bool:
    messages = session.get("messages") or []
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("pending"):
            messages[index]["content"] = content or "正在生成..."
            return True
    return False


def update_pending_message_agent_events(session: dict, events: list[dict]) -> bool:
    messages = session.get("messages") or []
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("pending"):
            messages[index]["agent_events"] = events
            return True
    return False


def prepare_chat_message(
    chat_id: str,
    content: str,
    model: str,
    timeout: int = 900,
    attachments: list[dict] | None = None,
    runtime_policy_override: dict | None = None,
) -> tuple[dict, dict]:
    content = content.strip()
    model = (model or "").strip() or "codex"
    attachments = attachments or []
    if not content and not attachments:
        raise ValueError("message is required")
    config = get_model_config(model)
    if not config:
        raise ValueError(f"model is not configured: {model}")
    status = registry_model_status(config)
    if not status.get("ready"):
        raise ValueError(f"model is not ready: {status.get('detail') or model}")

    with CHAT_LOCK:
        session = load_chat(chat_id)
        if session.get("status") == "running":
            raise ValueError("chat is already running a model call")
        saved_attachments = save_message_attachments(chat_id, attachments)
        user_message = new_message("user", content)
        if saved_attachments:
            user_message["attachments"] = saved_attachments
        session["messages"].append(user_message)
        if len(session["messages"]) == 1:
            session["title"] = title_from_message(content) if content else saved_attachments[0]["name"]
        pending_message = new_message("assistant", "正在生成...", model)
        pending_message["pending"] = True
        workflow_run = start_run(
            session,
            model=model,
            model_type=config.type,
            user_message=user_message,
            pending_message_id=pending_message["id"],
            runtime_policy_override=runtime_policy_override if isinstance(runtime_policy_override, dict) else {},
        )
        if workflow_run:
            pending_message["run_id"] = workflow_run["id"]
            if workflow_run.get("task_id"):
                user_message["task_id"] = workflow_run["task_id"]
                pending_message["task_id"] = workflow_run["task_id"]
        session["messages"].append(pending_message)
        session["status"] = "running"
        session["active_model"] = model
        session["active_started_at"] = current_iso()
        session["updated_at"] = current_iso()
        save_chat(session)

    prompt = build_chat_prompt(session, f"{config.label} ({config.id})")
    response_path = (
        chat_session_dir(chat_id)
        / f"turn-{len(session['messages']):03d}-{slugify(model, 'model')}.response.md"
    )
    call = {
        "chat_id": chat_id,
        "model": model,
        "config": config,
        "prompt": prompt,
        "session": session,
        "response_path": response_path,
        "timeout": timeout,
        "runtime_policy_override": runtime_policy_override if isinstance(runtime_policy_override, dict) else {},
        "run_id": workflow_run["id"] if workflow_run else "",
        "task_id": workflow_run.get("task_id") if workflow_run else "",
    }
    return public_chat(session), call


def run_chat_turn(call: dict) -> None:
    chat_id = call["chat_id"]
    model = call["model"]
    config = call["config"]
    response_path = call["response_path"]
    run_id = call.get("run_id") or ""
    try:
        metadata = run_model_cancellable(
            chat_id,
            config,
            call["prompt"],
            response_path,
            chat_session_dir(chat_id),
            call["timeout"],
            session=call.get("session"),
            runtime_policy_override=call.get("runtime_policy_override"),
        )
        response_text = response_path.read_text(encoding="utf-8").strip()
    except ChatCallStopped:
        with CHAT_LOCK:
            stopped_session = load_chat(chat_id)
            status_message = new_message("status", f"已停止 {model} 的当前回复。", model)
            if run_id:
                status_message["run_id"] = run_id
            append_or_replace_pending(stopped_session, status_message)
            finish_run(stopped_session, run_id, status="stopped", message_id=status_message["id"], summary=status_message["content"])
            stopped_session["status"] = "idle"
            stopped_session.pop("active_model", None)
            stopped_session.pop("active_started_at", None)
            stopped_session["updated_at"] = current_iso()
            save_chat(stopped_session)
            return
    except (ModelCallError, subprocess.TimeoutExpired) as exc:
        with CHAT_LOCK:
            failed_session = load_chat(chat_id)
            error_message = new_message("error", f"{model} 调用失败：{exc}", model)
            if run_id:
                error_message["run_id"] = run_id
            append_or_replace_pending(failed_session, error_message)
            finish_run(failed_session, run_id, status="failed", message_id=error_message["id"], error=str(exc))
            failed_session["status"] = "idle"
            failed_session.pop("active_model", None)
            failed_session.pop("active_started_at", None)
            failed_session["updated_at"] = current_iso()
            save_chat(failed_session)
        return
    except Exception as exc:
        with CHAT_LOCK:
            failed_session = load_chat(chat_id)
            error_message = new_message("error", f"{model} 调用失败：未预期错误：{exc}", model)
            if run_id:
                error_message["run_id"] = run_id
            append_or_replace_pending(failed_session, error_message)
            finish_run(failed_session, run_id, status="failed", message_id=error_message["id"], error=str(exc))
            failed_session["status"] = "idle"
            failed_session.pop("active_model", None)
            failed_session.pop("active_started_at", None)
            failed_session["updated_at"] = current_iso()
            save_chat(failed_session)
        return

    with CHAT_LOCK:
        finished_session = load_chat(chat_id)
        reasoning_summary, answer_text = split_assistant_response(response_text)
        assistant_message = new_message("assistant", answer_text, model)
        if reasoning_summary:
            assistant_message["reasoning_summary"] = reasoning_summary
            assistant_message["raw_content"] = response_text
        agent_events = metadata.get("agent_events") or metadata.get("events") or []
        if agent_events:
            assistant_message["agent_events"] = agent_events
        if run_id:
            assistant_message["run_id"] = run_id
            if call.get("task_id"):
                assistant_message["task_id"] = call.get("task_id")
        assistant_message["source"] = metadata
        record_events_from_metadata(finished_session, run_id, metadata)
        finish_run(
            finished_session,
            run_id,
            status="completed",
            message_id=assistant_message["id"],
            summary=answer_text,
            metadata=metadata,
        )
        append_or_replace_pending(finished_session, assistant_message)
        finished_session["status"] = "idle"
        finished_session.pop("active_model", None)
        finished_session.pop("active_started_at", None)
        finished_session["updated_at"] = current_iso()
        save_chat(finished_session)


def run_chat_turn_stream(call: dict, on_delta, on_event=None) -> tuple[str, dict]:
    chat_id = call["chat_id"]
    model = call["model"]
    config = call["config"]
    response_path = call["response_path"]
    run_id = call.get("run_id") or ""
    stream_state = {
        "raw": "",
        "agent_events": [],
        "last_saved_at": 0.0,
        "last_event_saved_at": 0.0,
    }

    def handle_delta(delta: str) -> None:
        if not delta:
            return
        stream_state["raw"] += delta
        on_delta(delta, stream_state["raw"])
        now = time.monotonic()
        if now - stream_state["last_saved_at"] < 0.4:
            return
        stream_state["last_saved_at"] = now
        with CHAT_LOCK:
            session = load_chat(chat_id)
            if update_pending_message_content(session, visible_stream_text(stream_state["raw"])):
                session["updated_at"] = current_iso()
                save_chat(session)

    def handle_agent_event(event_type: str, data: dict) -> None:
        event = {"type": event_type, **(data or {})}
        stream_state["agent_events"].append(event)
        if on_event:
            on_event(event_type, data)
        now = time.monotonic()
        if now - stream_state["last_event_saved_at"] < 0.2:
            return
        stream_state["last_event_saved_at"] = now
        with CHAT_LOCK:
            session = load_chat(chat_id)
            record_run_event(session, run_id, event)
            update_pending_message_agent_events(session, stream_state["agent_events"])
            session["updated_at"] = current_iso()
            save_chat(session)

    try:
        metadata = run_model_cancellable(
            chat_id,
            config,
            call["prompt"],
            response_path,
            chat_session_dir(chat_id),
            call["timeout"],
            on_delta=handle_delta,
            on_event=handle_agent_event,
            session=call.get("session"),
            runtime_policy_override=call.get("runtime_policy_override"),
        )
        response_text = response_path.read_text(encoding="utf-8").strip()
    except ChatCallStopped:
        with CHAT_LOCK:
            stopped_session = load_chat(chat_id)
            status_message = new_message("status", f"已停止 {model} 的当前回复。", model)
            if run_id:
                status_message["run_id"] = run_id
            append_or_replace_pending(stopped_session, status_message)
            finish_run(stopped_session, run_id, status="stopped", message_id=status_message["id"], summary=status_message["content"])
            stopped_session["status"] = "idle"
            stopped_session.pop("active_model", None)
            stopped_session.pop("active_started_at", None)
            stopped_session["updated_at"] = current_iso()
            save_chat(stopped_session)
            return "stopped", public_chat(stopped_session)
    except (ModelCallError, subprocess.TimeoutExpired) as exc:
        with CHAT_LOCK:
            failed_session = load_chat(chat_id)
            error_message = new_message("error", f"{model} 调用失败：{exc}", model)
            if run_id:
                error_message["run_id"] = run_id
            append_or_replace_pending(failed_session, error_message)
            finish_run(failed_session, run_id, status="failed", message_id=error_message["id"], error=str(exc))
            failed_session["status"] = "idle"
            failed_session.pop("active_model", None)
            failed_session.pop("active_started_at", None)
            failed_session["updated_at"] = current_iso()
            save_chat(failed_session)
            return "error", public_chat(failed_session)
    except Exception as exc:
        with CHAT_LOCK:
            failed_session = load_chat(chat_id)
            error_message = new_message("error", f"{model} 调用失败：未预期错误：{exc}", model)
            if run_id:
                error_message["run_id"] = run_id
            append_or_replace_pending(failed_session, error_message)
            finish_run(failed_session, run_id, status="failed", message_id=error_message["id"], error=str(exc))
            failed_session["status"] = "idle"
            failed_session.pop("active_model", None)
            failed_session.pop("active_started_at", None)
            failed_session["updated_at"] = current_iso()
            save_chat(failed_session)
            return "error", public_chat(failed_session)

    with CHAT_LOCK:
        finished_session = load_chat(chat_id)
        reasoning_summary, answer_text = split_assistant_response(response_text)
        assistant_message = new_message("assistant", answer_text, model)
        if reasoning_summary:
            assistant_message["reasoning_summary"] = reasoning_summary
            assistant_message["raw_content"] = response_text
        agent_events = metadata.get("agent_events") or metadata.get("events") or stream_state["agent_events"]
        if agent_events:
            assistant_message["agent_events"] = agent_events
        if run_id:
            assistant_message["run_id"] = run_id
            if call.get("task_id"):
                assistant_message["task_id"] = call.get("task_id")
        assistant_message["source"] = metadata
        record_events_from_metadata(finished_session, run_id, metadata)
        finish_run(
            finished_session,
            run_id,
            status="completed",
            message_id=assistant_message["id"],
            summary=answer_text,
            metadata=metadata,
        )
        append_or_replace_pending(finished_session, assistant_message)
        finished_session["status"] = "idle"
        finished_session.pop("active_model", None)
        finished_session.pop("active_started_at", None)
        finished_session["updated_at"] = current_iso()
        save_chat(finished_session)
        return "done", public_chat(finished_session)


def start_chat_message(
    chat_id: str,
    content: str,
    model: str,
    timeout: int = 900,
    attachments: list[dict] | None = None,
    runtime_policy_override: dict | None = None,
) -> dict:
    session, call = prepare_chat_message(chat_id, content, model, timeout, attachments, runtime_policy_override)
    thread = threading.Thread(target=run_chat_turn, args=(call,), daemon=True)
    thread.start()
    return session


def create_chat_task(chat_id: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    with CHAT_LOCK:
        session = load_chat(chat_id)
        task = create_task_from_latest_user(session, str(payload.get("title") or ""))
        status_message = new_message("status", f"已升级为任务：{task['title']}", "workflow")
        status_message["task_id"] = task["id"]
        session.setdefault("messages", []).append(status_message)
        session["updated_at"] = current_iso()
        save_chat(session)
        return public_chat(session)


def decide_chat_approval(chat_id: str, approval_id: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    status = str(payload.get("status") or "approved")
    note = str(payload.get("note") or "")
    with CHAT_LOCK:
        session = load_chat(chat_id)
        approval = decide_approval(session, approval_id, status, note)
        label = "已批准" if approval["status"] == "approved" else "已拒绝"
        status_message = new_message("status", f"{label} Agent 操作：{approval.get('action')}", "workflow")
        status_message["approval_id"] = approval["id"]
        if approval.get("run_id"):
            status_message["run_id"] = approval["run_id"]
        if approval.get("task_id"):
            status_message["task_id"] = approval["task_id"]
        session.setdefault("messages", []).append(status_message)
        session["updated_at"] = current_iso()
        save_chat(session)
        return public_chat(session)


def create_chat_learning(chat_id: str, payload: dict | None = None) -> dict:
    payload = payload or {}
    with CHAT_LOCK:
        session = load_chat(chat_id)
        learning = create_learning(
            session,
            run_id=str(payload.get("run_id") or ""),
            title=str(payload.get("title") or ""),
            content=str(payload.get("content") or ""),
        )
        status_message = new_message("status", f"已保存复用经验：{learning['title']}", "workflow")
        status_message["learning_id"] = learning["id"]
        if learning.get("run_id"):
            status_message["run_id"] = learning["run_id"]
        if learning.get("task_id"):
            status_message["task_id"] = learning["task_id"]
        session.setdefault("messages", []).append(status_message)
        session["updated_at"] = current_iso()
        save_chat(session)
        return public_chat(session)


def start_recovery_message(chat_id: str, run_id: str, timeout: int = 900) -> dict:
    with CHAT_LOCK:
        session = load_chat(chat_id)
        model, content = build_recovery_prompt(session, run_id)
    if not model:
        raise ValueError("run has no model to recover")
    return start_chat_message(chat_id, content, model, timeout=timeout)


class DebateDeskHandler(BaseHTTPRequestHandler):
    server_version = "AIDebateDesk/0.1"

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/":
                return self.serve_static("index.html")
            if path in {"/app.css", "/app.js"}:
                return self.serve_static(path.lstrip("/"))
            if path == "/api/health":
                return json_response(self, {"status": "ok", "checked_at": current_iso()})
            if path == "/api/models":
                return json_response(self, model_statuses())
            if path == "/api/models/status":
                return json_response(self, model_statuses())
            if path == "/api/models/doctor":
                query = parse_qs(parsed.query)
                smoke = query.get("smoke", ["0"])[0].lower() in {"1", "true", "yes"}
                include_disabled = query.get("include_disabled", ["0"])[0].lower() in {"1", "true", "yes"}
                return json_response(self, all_model_statuses(smoke=smoke, include_disabled=include_disabled))
            if path == "/api/config/models":
                return json_response(self, model_config_payload())
            if path == "/api/chat/sessions":
                return json_response(self, list_chat_sessions())
            if path.startswith("/api/chat/session/") and "/attachment/" in path:
                parts = path.strip("/").split("/")
                if len(parts) != 6:
                    return json_response(self, {"error": "invalid attachment path"}, HTTPStatus.NOT_FOUND)
                attachment_file = attachment_path(parts[3], parts[5])
                if not attachment_file.exists():
                    return text_response(self, "Not found", HTTPStatus.NOT_FOUND)
                content_type = mimetypes.guess_type(attachment_file.name)[0] or "application/octet-stream"
                return bytes_response(self, attachment_file.read_bytes(), content_type=content_type)
            if path.startswith("/api/chat/session/"):
                parts = path.strip("/").split("/")
                if len(parts) != 4:
                    return json_response(self, {"error": "invalid chat path"}, HTTPStatus.NOT_FOUND)
                with CHAT_LOCK:
                    session = public_chat(load_chat(parts[3]))
                return json_response(self, session)
            if path == "/api/jobs":
                with JOBS_LOCK:
                    jobs = [public_job(job) for job in JOBS.values()]
                jobs.sort(key=lambda job: job.get("created_at", ""), reverse=True)
                return json_response(self, jobs)
            if path.startswith("/api/job/"):
                parts = path.split("/")
                job_id = parts[3]
                with JOBS_LOCK:
                    if job_id not in JOBS:
                        return json_response(self, {"error": "job not found"}, HTTPStatus.NOT_FOUND)
                    job = public_job(JOBS[job_id])
                if len(parts) > 4 and parts[4] == "final":
                    final_path = job.get("final_path")
                    if not final_path or not Path(final_path).exists():
                        return text_response(self, "", HTTPStatus.NOT_FOUND)
                    return text_response(self, Path(final_path).read_text(encoding="utf-8"), content_type="text/markdown; charset=utf-8")
                return json_response(self, job)
            if path == "/api/tasks":
                return json_response(self, list_tasks())
            if path == "/api/task/final":
                query = parse_qs(parsed.query)
                task_path = safe_task_path(query.get("path", [""])[0])
                final_path = task_path / "final.md"
                if not final_path.exists():
                    return text_response(self, "", HTTPStatus.NOT_FOUND)
                return text_response(self, final_path.read_text(encoding="utf-8"), content_type="text/markdown; charset=utf-8")
        except Exception as exc:
            return json_response(self, {"error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
        return text_response(self, "Not found", HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path == "/api/chat/sessions":
                payload = read_body(self)
                with CHAT_LOCK:
                    session = public_chat(create_chat_session(payload.get("title") or "new chat"))
                return json_response(self, session, HTTPStatus.CREATED)
            if parsed.path.startswith("/api/chat/session/") and parsed.path.endswith("/task"):
                payload = read_body(self)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 5:
                    return json_response(self, {"error": "invalid chat path"}, HTTPStatus.NOT_FOUND)
                session = create_chat_task(parts[3], payload)
                return json_response(self, session)
            if "/approval/" in parsed.path and parsed.path.startswith("/api/chat/session/"):
                payload = read_body(self)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 6:
                    return json_response(self, {"error": "invalid approval path"}, HTTPStatus.NOT_FOUND)
                session = decide_chat_approval(parts[3], parts[5], payload)
                return json_response(self, session)
            if parsed.path.startswith("/api/chat/session/") and parsed.path.endswith("/learning"):
                payload = read_body(self)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 5:
                    return json_response(self, {"error": "invalid learning path"}, HTTPStatus.NOT_FOUND)
                session = create_chat_learning(parts[3], payload)
                return json_response(self, session)
            if parsed.path.startswith("/api/chat/session/") and parsed.path.endswith("/recover"):
                payload = read_body(self)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 7 or parts[4] != "run":
                    return json_response(self, {"error": "invalid recovery path"}, HTTPStatus.NOT_FOUND)
                session = start_recovery_message(parts[3], parts[5], timeout=int(payload.get("timeout") or 900))
                return json_response(self, session)
            if parsed.path.startswith("/api/chat/session/") and parsed.path.endswith("/message/stream"):
                payload = read_body(self)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 6:
                    return json_response(self, {"error": "invalid chat path"}, HTTPStatus.NOT_FOUND)
                return self.stream_chat_message(
                    chat_id=parts[3],
                    content=payload.get("content") or "",
                    model=payload.get("model") or "codex",
                    timeout=int(payload.get("timeout") or 900),
                    attachments=payload.get("attachments") or [],
                    runtime_policy_override=payload.get("runtime_policy_override") or {},
                )
            if parsed.path.startswith("/api/chat/session/") and parsed.path.endswith("/message"):
                payload = read_body(self)
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 5:
                    return json_response(self, {"error": "invalid chat path"}, HTTPStatus.NOT_FOUND)
                session = start_chat_message(
                    chat_id=parts[3],
                    content=payload.get("content") or "",
                    model=payload.get("model") or "codex",
                    timeout=int(payload.get("timeout") or 900),
                    attachments=payload.get("attachments") or [],
                    runtime_policy_override=payload.get("runtime_policy_override") or {},
                )
                return json_response(self, session)
            if parsed.path.startswith("/api/chat/session/") and parsed.path.endswith("/stop"):
                parts = parsed.path.strip("/").split("/")
                if len(parts) != 5:
                    return json_response(self, {"error": "invalid chat path"}, HTTPStatus.NOT_FOUND)
                session = stop_chat_message(parts[3])
                return json_response(self, session)
            if parsed.path == "/api/config/models":
                payload = read_body(self)
                config = save_api_model(payload)
                return json_response(self, config)
            if parsed.path == "/api/config/agents":
                payload = read_body(self)
                config = save_agent_model(payload)
                return json_response(self, config)
            if parsed.path == "/api/run":
                job = start_job(read_body(self))
                return json_response(self, job, HTTPStatus.CREATED)
            if parsed.path.startswith("/api/job/") and parsed.path.endswith("/stop"):
                job_id = parsed.path.split("/")[3]
                with JOBS_LOCK:
                    job = JOBS.get(job_id)
                if not job:
                    return json_response(self, {"error": "job not found"}, HTTPStatus.NOT_FOUND)
                proc = job.get("process")
                if proc and proc.poll() is None:
                    proc.terminate()
                    set_job(job_id, status="stopped")
                return json_response(self, public_job(get_job(job_id)))
        except Exception as exc:
            return json_response(self, {"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        return text_response(self, "Not found", HTTPStatus.NOT_FOUND)

    def stream_chat_message(
        self,
        chat_id: str,
        content: str,
        model: str,
        timeout: int,
        attachments: list[dict],
        runtime_policy_override: dict | None = None,
    ) -> None:
        session, call = prepare_chat_message(chat_id, content, model, timeout, attachments, runtime_policy_override)
        start_sse_response(self)
        connected = {"ok": sse_send(self, "session", {"session": session})}

        def send_delta(delta: str, raw_content: str) -> None:
            if not connected["ok"]:
                with CHAT_LOCK:
                    CHAT_STOP_REQUESTS.add(chat_id)
                return
            if not delta and not raw_content:
                return
            connected["ok"] = sse_send(
                self,
                "delta",
                {
                    "delta": delta,
                    "content": visible_stream_text(raw_content),
                },
            )
            if not connected["ok"]:
                with CHAT_LOCK:
                    CHAT_STOP_REQUESTS.add(chat_id)

        def send_agent_event(event_type: str, data: dict) -> None:
            if not connected["ok"]:
                with CHAT_LOCK:
                    CHAT_STOP_REQUESTS.add(chat_id)
                return
            connected["ok"] = sse_send(self, event_type, data)
            if not connected["ok"]:
                with CHAT_LOCK:
                    CHAT_STOP_REQUESTS.add(chat_id)

        event, final_session = run_chat_turn_stream(call, send_delta, send_agent_event)
        if connected["ok"]:
            sse_send(self, event, {"session": final_session})
        self.close_connection = True
        return None

    def serve_static(self, filename: str) -> None:
        path = (WEB_DIR / filename).resolve()
        if WEB_DIR.resolve() not in path.parents and path != WEB_DIR.resolve():
            return text_response(self, "Forbidden", HTTPStatus.FORBIDDEN)
        if not path.exists():
            return text_response(self, "Not found", HTTPStatus.NOT_FOUND)
        content_type = "text/html; charset=utf-8"
        if filename.endswith(".css"):
            content_type = "text/css; charset=utf-8"
        elif filename.endswith(".js"):
            content_type = "application/javascript; charset=utf-8"
        return text_response(self, path.read_text(encoding="utf-8"), content_type=content_type)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="AI Debate Desk local web UI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    WEB_INPUTS_DIR.mkdir(exist_ok=True)
    CHAT_DIR.mkdir(exist_ok=True)
    server = ThreadingHTTPServer((args.host, args.port), DebateDeskHandler)
    print(f"AI Debate Desk web UI: http://{args.host}:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
