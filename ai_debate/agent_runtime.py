from __future__ import annotations

import json
import re
from typing import Any, Callable

from ai_debate.agent_tools import allowed_tool_ids, execute_tool, tool_event_summary, tool_manifest
from ai_debate.model_registry import ModelConfig


BaseModelRunner = Callable[[str, Callable[[str], None] | None], tuple[str, dict[str, Any]]]
AgentEventHandler = Callable[[str, dict[str, Any]], None]


def run_native_agent(
    config: ModelConfig,
    session: dict,
    user_prompt: str,
    run_base_model: BaseModelRunner,
    on_delta: Callable[[str], None] | None = None,
    on_event: AgentEventHandler | None = None,
) -> tuple[str, dict[str, Any]]:
    events: list[dict[str, Any]] = []

    def emit(event_type: str, data: dict[str, Any]) -> None:
        event = {"type": event_type, **data}
        events.append(event)
        if on_event:
            on_event(event_type, data)

    last_user = last_user_message(session)
    search_query = derive_search_query(last_user)
    allowed = allowed_tool_ids(config.tools)
    plan = build_plan(allowed, last_user)
    emit("agent_plan", {"items": plan})

    context = {
        "session": session,
        "user_message": last_user,
        "search_query": search_query,
    }
    tool_results: list[dict[str, Any]] = []

    for tool_id, args in selected_tool_calls(allowed, search_query):
        call_id = f"call_{len(tool_results) + 1:02d}"
        emit("tool_call", {"id": call_id, "tool": tool_id, "args": args})
        try:
            result = execute_tool(tool_id, args, context)
            result_payload = {
                "id": call_id,
                "tool": tool_id,
                "summary": tool_event_summary(result),
                "preview": result.get("preview", ""),
            }
            emit("tool_result", result_payload)
            tool_results.append({"tool": tool_id, "args": args, "result": result})
        except Exception as exc:
            result_payload = {"id": call_id, "tool": tool_id, "summary": f"工具调用失败：{exc}"}
            emit("tool_result", result_payload)
            tool_results.append({"tool": tool_id, "args": args, "error": str(exc)})

    final_prompt = build_final_prompt(config, session, user_prompt, tool_results)
    raw_text, base_metadata = run_base_model(final_prompt, on_delta)
    metadata = {
        "adapter": "native_agent",
        "agent_id": config.id,
        "base_model": config.base_model,
        "events": events,
        "agent_events": events,
        "base": base_metadata,
    }
    return raw_text, metadata


def selected_tool_calls(allowed: list[str], search_query: str) -> list[tuple[str, dict[str, Any]]]:
    calls: list[tuple[str, dict[str, Any]]] = []
    if "app.get_state" in allowed:
        calls.append(("app.get_state", {}))
    if "models.status" in allowed:
        calls.append(("models.status", {}))
    if "project.search" in allowed:
        calls.append(("project.search", {"query": search_query}))
    if "chat.summarize" in allowed:
        calls.append(("chat.summarize", {}))
    return calls


def build_plan(allowed: list[str], last_user: str) -> list[str]:
    items = ["读取当前会话和用户目标"]
    if "models.status" in allowed:
        items.append("检查当前可用模型状态")
    if "project.search" in allowed:
        items.append("搜索项目中和问题相关的代码或文档")
    if "chat.summarize" in allowed:
        items.append("压缩当前会话上下文")
    items.append("基于工具结果给出可执行回复")
    return items[:6]


def build_final_prompt(
    config: ModelConfig,
    session: dict,
    user_prompt: str,
    tool_results: list[dict[str, Any]],
) -> str:
    manifest = tool_manifest(config.tools)
    results_json = json.dumps(tool_results, ensure_ascii=False, indent=2)
    return f"""你正在作为「{config.label}」这个本地 Agent 回复用户。

你不是普通聊天模型：你已经通过白名单工具读取了部分本地状态。请基于这些工具结果回答，而不是假设。

用户最后的问题：
{last_user_message(session)}

可用工具清单：
{json.dumps(manifest, ensure_ascii=False, indent=2)}

本轮已执行的工具结果：
{results_json}

原始多模型上下文提示：
{user_prompt}

回复要求：
- 先说明你实际检查了什么。
- 如果工具结果不足，明确说还缺什么。
- 如果发现具体问题，给出下一步动作。
- 不要声称执行了未列在工具结果里的动作。
- 不要展示隐藏思考链，只输出公开思路摘要和正式回复。

输出格式必须严格如下：
<reasoning_summary>
用 3-6 条要点说明公开思路摘要。
</reasoning_summary>
<answer>
正式回复正文。
</answer>
"""


def last_user_message(session: dict) -> str:
    for message in reversed(session.get("messages") or []):
        if message.get("role") == "user":
            return str(message.get("content") or "")
    return ""


def derive_search_query(text: str) -> str:
    lowered = (text or "").lower()
    candidates = [
        ("agent", ["agent", "代理", "工具调用"]),
        ("stream", ["stream", "流式", "sse"]),
        ("model", ["model", "模型"]),
        ("message", ["message", "聊天", "消息", "对话"]),
        ("config", ["config", "配置"]),
        ("attachment", ["attachment", "附件", "文件", "图片"]),
    ]
    for query, words in candidates:
        if any(word in lowered for word in words):
            return query
    stripped = re.sub(r"\s+", " ", text or "").strip()
    return stripped[:80] if stripped and len(stripped) <= 80 else "agent"
