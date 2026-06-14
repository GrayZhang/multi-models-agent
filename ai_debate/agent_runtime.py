from __future__ import annotations

import json
import re
from typing import Any, Callable

from ai_debate.agent_policy import mode_label, resolve_runtime_policy
from ai_debate.agent_tools import allowed_tool_ids, execute_tool, tool_allowed_by_policy, tool_event_summary, tool_manifest
from ai_debate.model_registry import ModelConfig
from ai_debate.workflow import action_requires_approval, approval_key, has_approved_action


BaseModelRunner = Callable[[str, Callable[[str], None] | None], tuple[str, dict[str, Any]]]
AgentEventHandler = Callable[[str, dict[str, Any]], None]
DelegateModelSelector = Callable[[list[str], ModelConfig, list[dict[str, Any]]], dict[str, Any] | None]
DelegateModelRunner = Callable[[str, dict[str, Any], Callable[[str], None] | None], tuple[str, dict[str, Any]]]


CAPABILITY_LABELS = {
    "web_search": "联网搜索",
    "web_fetch": "网页抓取",
    "vision": "图片理解",
}
ACTION_TOOLS = {"fs.write", "fs.patch", "shell.run", "web.start", "web.check"}


def run_native_agent(
    config: ModelConfig,
    session: dict,
    user_prompt: str,
    run_base_model: BaseModelRunner,
    on_delta: Callable[[str], None] | None = None,
    on_event: AgentEventHandler | None = None,
    select_delegate_model: DelegateModelSelector | None = None,
    run_delegate_model: DelegateModelRunner | None = None,
    runtime_policy_override: dict[str, Any] | None = None,
) -> tuple[str, dict[str, Any]]:
    events: list[dict[str, Any]] = []

    def emit(event_type: str, data: dict[str, Any]) -> None:
        event = {"type": event_type, **data}
        events.append(event)
        if on_event:
            on_event(event_type, data)

    last_user = last_user_message(session)
    search_query = derive_search_query(last_user)
    runtime_policy = resolve_runtime_policy(config.runtime_policy, runtime_policy_override, last_user)
    allowed = [
        tool_id
        for tool_id in allowed_tool_ids(config.tools)
        if tool_allowed_by_policy(tool_id, runtime_policy)
    ]
    emit(
        "agent_policy",
        {
            "label": "运行策略",
            "mode": runtime_policy.get("resolved_mode"),
            "requested_mode": runtime_policy.get("mode"),
            "summary": f"本轮模式：{mode_label(str(runtime_policy.get('resolved_mode')))}。{runtime_policy.get('mode_reason')}",
        },
    )
    plan = build_plan(allowed, last_user)
    emit("agent_plan", {"items": plan})

    context = {
        "session": session,
        "chat_id": session.get("id"),
        "user_message": last_user,
        "search_query": search_query,
        "runtime_policy": runtime_policy,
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

    action_results: list[dict[str, Any]] = []
    if should_request_action_plan(last_user, allowed):
        emit(
            "agent_action_plan",
            {
                "label": "行动规划",
                "summary": "检测到本轮需要改文件、跑脚本或检查服务，正在生成受控工具调用。",
            },
        )
        try:
            action_prompt = build_action_plan_prompt(config, session, user_prompt, tool_results, allowed, runtime_policy)
            action_text, action_metadata = run_base_model(action_prompt, None)
            action_calls = parse_action_calls(action_text, allowed)
            emit(
                "agent_action_plan_result",
                {
                    "label": "行动规划结果",
                    "summary": f"计划执行 {len(action_calls)} 个工具调用。",
                    "preview": truncate(action_text, 1200),
                },
            )
            for action in action_calls:
                call_id = f"call_{len(tool_results) + len(action_results) + 1:02d}"
                tool_id = action["tool"]
                args = action.get("args") or {}
                emit("tool_call", {"id": call_id, "tool": tool_id, "args": redact_tool_args(tool_id, args)})
                if action_requires_approval(tool_id, runtime_policy):
                    approved = has_approved_action(session, tool_id, redact_tool_args(tool_id, args))
                    if approved:
                        emit(
                            "approval_used",
                            {
                                "id": call_id,
                                "tool": tool_id,
                                "approval_id": approved.get("id"),
                                "summary": f"已使用审批 {approved.get('id')} 执行 {tool_id}。",
                            },
                        )
                    else:
                        key = approval_key(tool_id, redact_tool_args(tool_id, args))
                        summary = f"{tool_id} 会直接影响项目目录，需用户批准后再执行。"
                        emit(
                            "approval_required",
                            {
                                "id": call_id,
                                "tool": tool_id,
                                "args": redact_tool_args(tool_id, args),
                                "approval_key": key,
                                "summary": summary,
                            },
                        )
                        payload = {
                            "tool": tool_id,
                            "args": redact_tool_args(tool_id, args),
                            "error": "waiting_for_approval",
                            "approval_key": key,
                        }
                        action_results.append(payload)
                        tool_results.append(payload)
                        continue
                try:
                    result = execute_tool(tool_id, args, context)
                    result_payload = {
                        "id": call_id,
                        "tool": tool_id,
                        "summary": tool_event_summary(result),
                        "preview": result.get("preview", ""),
                    }
                    emit("tool_result", result_payload)
                    payload = {
                        "tool": tool_id,
                        "args": redact_tool_args(tool_id, args),
                        "result": result,
                    }
                    action_results.append(payload)
                    tool_results.append(payload)
                except Exception as exc:
                    result_payload = {"id": call_id, "tool": tool_id, "summary": f"工具调用失败：{exc}"}
                    emit("tool_result", result_payload)
                    payload = {"tool": tool_id, "args": redact_tool_args(tool_id, args), "error": str(exc)}
                    action_results.append(payload)
                    tool_results.append(payload)
        except Exception as exc:
            emit("agent_action_error", {"label": "行动规划失败", "summary": f"未能生成或执行行动计划：{exc}"})

    capability_needs = detect_capability_needs(last_user, session)
    delegate_results: list[dict[str, Any]] = []
    if should_delegate(capability_needs, allowed, config.capabilities) and select_delegate_model and run_delegate_model:
        delegate = select_delegate_model(capability_needs, config, tool_results)
        need_text = " / ".join(capability_label(item) for item in capability_needs)
        if delegate:
            emit(
                "agent_delegate",
                {
                    "label": "AI 自动补位",
                    "target_model": delegate.get("id"),
                    "target_label": delegate.get("label"),
                    "capabilities": capability_needs,
                    "summary": f"检测到需要 {need_text}，调用 {delegate.get('label') or delegate.get('id')} 补位。",
                },
            )
            delegate_prompt = build_delegate_prompt(config, session, user_prompt, tool_results, capability_needs, delegate)
            try:
                delegate_text, delegate_metadata = run_delegate_model(delegate_prompt, delegate, None)
                delegate_result = {
                    "model": delegate.get("id"),
                    "label": delegate.get("label"),
                    "capabilities": capability_needs,
                    "content": delegate_text,
                    "metadata": delegate_metadata,
                }
                delegate_results.append(delegate_result)
                emit(
                    "agent_delegate_result",
                    {
                        "label": "AI 补位结果",
                        "target_model": delegate.get("id"),
                        "summary": f"{delegate.get('label') or delegate.get('id')} 已返回补位结果。",
                        "preview": truncate(delegate_text, 800),
                    },
                )
            except Exception as exc:
                delegate_results.append(
                    {
                        "model": delegate.get("id"),
                        "label": delegate.get("label"),
                        "capabilities": capability_needs,
                        "error": str(exc),
                    }
                )
                emit(
                    "agent_delegate_error",
                    {
                        "label": "AI 补位失败",
                        "target_model": delegate.get("id"),
                        "summary": f"{delegate.get('label') or delegate.get('id')} 补位失败：{exc}",
                    },
                )
        else:
            emit(
                "capability_gap",
                {
                    "label": "能力缺口",
                    "capabilities": capability_needs,
                    "summary": f"检测到需要 {need_text}，但当前没有 ready 的模型可用于补位。",
                },
            )

    final_prompt = build_final_prompt(config, session, user_prompt, tool_results, delegate_results, runtime_policy)
    raw_text, base_metadata = run_base_model(final_prompt, on_delta)
    metadata = {
        "adapter": "native_agent",
        "agent_id": config.id,
        "base_model": config.base_model,
        "runtime_policy": runtime_policy,
        "capability_needs": capability_needs,
        "action_results": action_results,
        "delegate_results": delegate_results,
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
    if "web.check" in allowed and should_check_web(search_query):
        calls.append(("web.check", {}))
    return calls


def build_plan(allowed: list[str], last_user: str) -> list[str]:
    items = ["读取当前会话和用户目标"]
    if "models.status" in allowed:
        items.append("检查当前可用模型状态")
    if "project.search" in allowed:
        items.append("搜索项目中和问题相关的代码或文档")
    if "chat.summarize" in allowed:
        items.append("压缩当前会话上下文")
    if "ai.delegate" in allowed:
        items.append("必要时委托具备能力的模型补位")
    if any(tool in allowed for tool in ACTION_TOOLS):
        items.append("必要时执行受控本地开发工具")
    items.append("基于工具结果给出可执行回复")
    return items[:6]


def build_final_prompt(
    config: ModelConfig,
    session: dict,
    user_prompt: str,
    tool_results: list[dict[str, Any]],
    delegate_results: list[dict[str, Any]],
    runtime_policy: dict[str, Any],
) -> str:
    manifest = tool_manifest(config.tools)
    results_json = json.dumps(tool_results, ensure_ascii=False, indent=2)
    delegates_json = json.dumps(delegate_results, ensure_ascii=False, indent=2)
    return f"""你正在作为「{config.label}」这个本地 Agent 回复用户。

你不是普通聊天模型：你已经通过白名单工具读取了部分本地状态；如果本轮有“AI 自动补位结果”，它是你为解决能力缺口而调用其他模型得到的结果。请综合这些结果回答，而不是假设。

用户最后的问题：
{last_user_message(session)}

可用工具清单：
{json.dumps(manifest, ensure_ascii=False, indent=2)}

本轮已执行的工具结果：
{results_json}

本轮 AI 自动补位结果：
{delegates_json}

本轮 Agent 运行策略：
{json.dumps(runtime_policy, ensure_ascii=False, indent=2)}

原始多模型上下文提示：
{user_prompt}

回复要求：
- 先说明你实际检查了什么。
- 如果调用了其他模型补位，要把它当作本轮已获得的信息，并说明“我调用了哪个模型补位”，不要再说自己无法联网或无法抓取。
- 如果执行了 fs.write、fs.patch、shell.run、web.start 或 web.check，要明确说明实际执行结果；如果失败，说明失败原因。
- 如果工具结果里出现 waiting_for_approval，说明动作尚未执行，必须请用户在界面审批后再恢复运行。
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


def build_action_plan_prompt(
    config: ModelConfig,
    session: dict,
    user_prompt: str,
    tool_results: list[dict[str, Any]],
    allowed: list[str],
    runtime_policy: dict[str, Any],
) -> str:
    enabled_action_tools = [tool for tool in allowed if tool in ACTION_TOOLS]
    return f"""你正在为本地 Agent「{config.label}」生成一组受控工具调用。

用户最后的问题：
{last_user_message(session)}

已执行的只读工具结果：
{json.dumps(tool_results, ensure_ascii=False, indent=2)}

完整上下文：
{user_prompt}

本轮允许使用的行动工具：
{json.dumps(enabled_action_tools, ensure_ascii=False)}

本轮运行策略：
{json.dumps(runtime_policy, ensure_ascii=False, indent=2)}

工具参数格式：
- fs.write: {{"path":"相对项目路径","content":"完整文件内容","mode":"overwrite|append|create"}}
- fs.patch: {{"patch":"unified diff 补丁，路径必须是项目相对路径"}}
- shell.run: {{"command":"./scripts/doctor.sh 或 ./scripts/bootstrap.sh 或 npm run build 或 python3 -m py_compile ...","cwd":". 或 frontend","timeout":120}}
- web.start: {{"base_url":"http://127.0.0.1:8787"}}
- web.check: {{"base_url":"http://127.0.0.1:8787"}}

安全规则：
- 只输出 JSON，不要解释。
- 如果用户只是询问方案、评价或讨论，不要调用写入/执行工具，返回空数组。
- 如果本轮 resolved_mode 是 read_only，不要调用写入或执行工具。
- 如果本轮 resolved_mode 是 sandbox，写文件、打补丁、运行命令都会落在沙箱副本里；不要启动 Web 服务。
- 如果本轮 resolved_mode 是 project，才允许直接修改项目目录。
- 不要调用 doctor.sh --smoke，因为它可能消耗模型/API 额度。
- 不要读取或写入 chats、debates、logs、web_inputs、frontend/node_modules、frontend/dist、.git。
- 不要输出 shell 操作符；不要使用 rm、sudo、git reset、git checkout。
- 最多输出 4 个工具调用。

输出 JSON 格式：
{{"tool_calls":[{{"tool":"web.check","args":{{"base_url":"http://127.0.0.1:8787"}}}}]}}
"""


def build_delegate_prompt(
    config: ModelConfig,
    session: dict,
    user_prompt: str,
    tool_results: list[dict[str, Any]],
    capability_needs: list[str],
    delegate: dict[str, Any],
) -> str:
    need_text = " / ".join(capability_label(item) for item in capability_needs)
    return f"""你正在被本地 Agent「{config.label}」临时调用，用于补齐它当前缺少的能力。

需要补齐的能力：{need_text}
被调用模型：{delegate.get('label') or delegate.get('id')}

用户最后的问题：
{last_user_message(session)}

Agent 已执行的本地工具结果：
{json.dumps(tool_results, ensure_ascii=False, indent=2)}

完整对话上下文：
{user_prompt}

请直接完成能力补位：
- 如果需要联网搜索或抓取 URL，请使用你当前可用的联网/抓取工具完成核对。
- 如果无法完成，请明确说明阻塞原因。
- 不要输出隐藏思考链。
- 输出一段可以被上游 Agent 直接引用的结果，包含关键结论、证据来源或不确定点。
"""


def detect_capability_needs(last_user: str, session: dict) -> list[str]:
    text = last_user or ""
    lowered = text.lower()
    needs: list[str] = []
    has_url = bool(re.search(r"https?://\S+", text))
    if has_url:
        needs.append("web_fetch")
    web_markers = [
        "联网",
        "搜索",
        "查一下",
        "查下",
        "看看这个链接",
        "打开这个",
        "网页",
        "网站",
        "github",
        "官网",
        "最新",
        "今天",
        "现在",
        "新闻",
        "实时",
    ]
    if has_url or any(marker in lowered for marker in web_markers):
        needs.append("web_search")
    if mentions_image(text, session):
        needs.append("vision")
    return unique(needs)


def should_request_action_plan(last_user: str, allowed: list[str]) -> bool:
    if not any(tool in allowed for tool in ACTION_TOOLS):
        return False
    lowered = (last_user or "").lower()
    markers = [
        "改",
        "修改",
        "实现",
        "修复",
        "写入",
        "创建",
        "跑脚本",
        "执行",
        "运行",
        "启动",
        "重启",
        "部署",
        "检查 web",
        "检查web",
        "web 服务",
        "web服务",
        "doctor.sh",
        "bootstrap.sh",
        "start-web.sh",
        "npm run build",
        "py_compile",
    ]
    return any(marker in lowered for marker in markers)


def should_check_web(search_query: str) -> bool:
    lowered = (search_query or "").lower()
    return any(marker in lowered for marker in ("web", "服务", "health", "status", "启动"))


def parse_action_calls(raw_text: str, allowed: list[str]) -> list[dict[str, Any]]:
    payload = extract_json_object(raw_text)
    raw_calls = payload.get("tool_calls") if isinstance(payload, dict) else []
    if not isinstance(raw_calls, list):
        return []
    result: list[dict[str, Any]] = []
    allowed_actions = set(allowed).intersection(ACTION_TOOLS)
    for item in raw_calls:
        if not isinstance(item, dict):
            continue
        tool = str(item.get("tool") or "").strip()
        args = item.get("args") if isinstance(item.get("args"), dict) else {}
        if tool in allowed_actions:
            result.append({"tool": tool, "args": args})
        if len(result) >= 4:
            break
    return result


def extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if not text:
        return {}
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fenced:
        text = fenced.group(1).strip()
    if not text.startswith("{"):
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            text = text[start : end + 1]
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def redact_tool_args(tool_id: str, args: dict[str, Any]) -> dict[str, Any]:
    if tool_id == "fs.write":
        safe = dict(args)
        if "content" in safe:
            safe["content"] = truncate(str(safe.get("content") or ""), 800)
        return safe
    if tool_id == "fs.patch":
        safe = dict(args)
        if "patch" in safe:
            safe["patch"] = truncate(str(safe.get("patch") or ""), 1200)
        return safe
    return args


def should_delegate(capability_needs: list[str], allowed_tools: list[str], declared_capabilities: list[str]) -> bool:
    if not capability_needs:
        return False
    if "ai.delegate" in allowed_tools:
        return True
    local_capabilities = local_tool_capabilities(allowed_tools)
    declared = set(declared_capabilities or [])
    return any(need in declared and need not in local_capabilities for need in capability_needs)


def local_tool_capabilities(allowed_tools: list[str]) -> set[str]:
    capabilities = {"text"}
    if "project.search" in allowed_tools or "project.read" in allowed_tools:
        capabilities.add("file_read")
        capabilities.add("files")
    return capabilities


def mentions_image(text: str, session: dict) -> bool:
    if any(word in text for word in ("图片", "照片", "截图", "图里", "图中")):
        return True
    for message in reversed(session.get("messages") or []):
        if message.get("role") != "user":
            continue
        return any(str(item.get("type") or "").startswith("image/") for item in message.get("attachments") or [])
    return False


def unique(items: list[str]) -> list[str]:
    result: list[str] = []
    for item in items:
        if item not in result:
            result.append(item)
    return result


def capability_label(capability: str) -> str:
    return CAPABILITY_LABELS.get(capability, capability)


def truncate(text: str, limit: int) -> str:
    value = text or ""
    if len(value) <= limit:
        return value
    return value[:limit].rstrip() + f"\n\n[truncated {len(value) - limit} chars]"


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
