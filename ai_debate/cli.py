from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from textwrap import dedent


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEBATES_DIR = PROJECT_ROOT / "debates"


MODE_FOCUS = {
    "general": [
        "核心结论是否成立",
        "推理链条是否完整",
        "关键假设是否说清楚",
        "是否存在明显遗漏和过度自信",
        "最终答案是否能直接帮助用户决策",
    ],
    "investment": [
        "事实、日期、财务数据和估值口径是否可能过期或不一致",
        "增长假设、竞争格局、盈利能力和现金流判断是否过度乐观",
        "风险、反例、仓位/情景分析是否遗漏",
        "哪些结论必须联网或查原始财报后才能确认",
        "最终结论是否能转化成可执行的投资检查清单",
    ],
    "product": [
        "目标用户是否足够具体，付费意愿是否真实",
        "AI 到底降低了什么成本或创造了什么新交付物",
        "MVP 是否足够小，验证标准是否清晰",
        "差异化是否成立，过去为什么没人做成",
        "是否适合当前资源、渠道和能力边界",
    ],
    "technical": [
        "架构是否过度设计，第一版是否能快速落地",
        "模块边界、数据结构、失败恢复是否清晰",
        "依赖是否稳定，是否存在权限/安全/隐私风险",
        "调试、测试、日志和验收标准是否完整",
        "哪些部分应该延后，哪些必须现在实现",
    ],
    "reading": [
        "作者核心观点是否被准确复述",
        "隐含前提、推理跳跃和反例是否被指出",
        "哪些概念值得沉淀为笔记",
        "哪些结论只是作者立场而不是事实",
        "最终输出是否能变成可复用的读书/文章拆解",
    ],
}


ROLE_LABELS = {
    "proposal": "主回答模型生成初稿",
    "critic_review": "反方模型严格审稿",
    "primary_revision": "主回答模型逐条回应并修订",
    "critic_final_review": "反方模型最终复核",
    "judge_synthesis": "裁判模型综合终稿",
}

CLI_ACTORS = {
    "codex": "codex",
    "codex-cli": "codex",
    "codex_cli": "codex",
    "claude": "claude",
    "claude-code": "claude",
    "claude_code": "claude",
    "claude-cli": "claude",
    "claude_cli": "claude",
}


@dataclass
class InputDoc:
    raw: str
    question: str
    background: str
    draft: str
    focus: str


class ModelCallError(RuntimeError):
    """Raised when an automatic model call fails."""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def slugify(value: str, fallback: str = "debate") -> str:
    value = re.sub(r"`[^`]+`", "", value)
    value = re.sub(r"https?://\S+", "", value)
    value = re.sub(r"[^\w\u4e00-\u9fff]+", "-", value, flags=re.UNICODE)
    value = value.strip("-_").lower()
    if not value:
        return fallback
    return value[:48].strip("-_") or fallback


def extract_section(markdown: str, names: list[str]) -> str:
    escaped = "|".join(re.escape(name) for name in names)
    pattern = re.compile(
        rf"(?ims)^#{{1,3}}\s*(?:{escaped})\s*$\n(.*?)(?=^#{{1,3}}\s+|\Z)"
    )
    match = pattern.search(markdown)
    return match.group(1).strip() if match else ""


def parse_input(path: Path) -> InputDoc:
    raw = path.read_text(encoding="utf-8")
    question = extract_section(raw, ["问题", "原问题", "Question"]) or first_nonempty(raw)
    background = extract_section(raw, ["背景", "上下文", "资料", "Background", "Context"])
    draft = extract_section(raw, ["初稿", "已有回答", "ChatGPT 回答", "GPT 回答", "Draft"])
    focus = extract_section(raw, ["希望重点检查", "检查重点", "重点", "Focus"])
    return InputDoc(raw=raw, question=question, background=background, draft=draft, focus=focus)


def first_nonempty(text: str) -> str:
    for line in text.splitlines():
        stripped = line.strip(" #\t")
        if stripped:
            return stripped
    return "未命名问题"


def load_trace(task_dir: Path) -> dict:
    trace_path = task_dir / "trace.json"
    if not trace_path.exists():
        raise SystemExit(f"找不到 trace.json：{trace_path}")
    return json.loads(trace_path.read_text(encoding="utf-8"))


def save_trace(task_dir: Path, trace: dict) -> None:
    (task_dir / "trace.json").write_text(
        json.dumps(trace, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def make_task_dir(base_dir: Path, slug: str) -> Path:
    date_prefix = datetime.now().strftime("%Y-%m-%d")
    candidate = base_dir / f"{date_prefix}-{slug}"
    if not candidate.exists():
        candidate.mkdir(parents=True)
        return candidate
    for index in range(2, 100):
        numbered = base_dir / f"{date_prefix}-{slug}-{index}"
        if not numbered.exists():
            numbered.mkdir(parents=True)
            return numbered
    raise SystemExit("无法创建唯一输出目录，请清理 debates/ 后重试。")


def create_task(
    input_file: str,
    mode: str,
    rounds: int,
    primary: str,
    critic: str,
    judge: str,
    output: str,
    slug: str = "",
) -> tuple[Path, dict, dict | None]:
    input_path = Path(input_file).expanduser().resolve()
    if not input_path.exists():
        raise SystemExit(f"输入文件不存在：{input_path}")
    doc = parse_input(input_path)
    task_slug = slugify(slug or doc.question)
    output_base = Path(output).expanduser().resolve() if output else DEFAULT_DEBATES_DIR
    task_dir = make_task_dir(output_base, task_slug)
    shutil.copyfile(input_path, task_dir / "input.md")

    trace = {
        "task_id": task_dir.name,
        "created_at": now_iso(),
        "mode": mode,
        "primary": primary,
        "critic": critic,
        "judge": judge or primary,
        "rounds_requested": rounds,
        "initial_draft_present": bool(doc.draft),
        "initial_draft": doc.draft,
        "custom_focus": doc.focus,
        "planned_steps": build_steps(bool(doc.draft), rounds),
        "events": [],
        "status": "running",
        "stop_reason": "",
    }
    waiting = write_next_prompt(task_dir, trace)
    save_trace(task_dir, trace)
    return task_dir, trace, waiting


def build_steps(has_draft: bool, rounds: int) -> list[str]:
    steps: list[str] = []
    if not has_draft:
        steps.append("proposal")
    for _ in range(max(rounds, 1)):
        steps.append("critic_review")
        steps.append("primary_revision")
    steps.append("critic_final_review")
    steps.append("judge_synthesis")
    return steps


def actor_for_step(step: str, trace: dict) -> str:
    if step in {"proposal", "primary_revision"}:
        return trace["primary"]
    if step in {"critic_review", "critic_final_review"}:
        return trace["critic"]
    return trace["judge"]


def step_slug(step: str) -> str:
    return step.replace("_", "-")


def focus_block(mode: str, custom_focus: str) -> str:
    focus_items = MODE_FOCUS.get(mode, MODE_FOCUS["general"])
    lines = "\n".join(f"- {item}" for item in focus_items)
    if custom_focus:
        return f"{lines}\n\n用户特别希望检查：\n{custom_focus}"
    return lines


def completed_context(task_dir: Path, trace: dict) -> str:
    parts: list[str] = []
    for event in trace["events"]:
        if event.get("status") != "completed":
            continue
        response_path = task_dir / event["response_file"]
        if not response_path.exists():
            continue
        parts.append(
            f"## Step {event['index']:02d}：{ROLE_LABELS[event['step']]}\n\n"
            f"模型/入口：{event['actor']}\n\n"
            f"{response_path.read_text(encoding='utf-8').strip()}"
        )
    return "\n\n---\n\n".join(parts).strip()


def latest_completed_response(task_dir: Path, trace: dict) -> str:
    for event in reversed(trace["events"]):
        if event.get("status") == "completed":
            response_path = task_dir / event["response_file"]
            if response_path.exists():
                return response_path.read_text(encoding="utf-8").strip()
    return ""


def prompt_for_step(task_dir: Path, trace: dict, event: dict) -> str:
    mode = trace["mode"]
    input_text = (task_dir / "input.md").read_text(encoding="utf-8").strip()
    context = completed_context(task_dir, trace)
    latest = latest_completed_response(task_dir, trace)
    common = f"""你正在参与一个多模型交叉审稿流程。

任务模式：{mode}
当前步骤：Step {event['index']:02d} - {ROLE_LABELS[event['step']]}
你的身份/入口：{event['actor']}

审稿重点：
{focus_block(mode, trace.get("custom_focus", ""))}

共同规则：
- 你是通过自动化 CLI 被调用的文本审稿模型；只输出本步骤答案，不要尝试调用工具或操作文件。
- 不要客套，不要只说“整体不错”。
- 不要重复前文，除非是为了指出具体问题。
- 必须区分事实判断、逻辑判断、价值判断和需要外部验证的数据。
- 如果信息不足，明确说缺什么证据。
- 输出要能推进下一轮，而不是制造更多泛泛问题。

用户原始输入：
```markdown
{input_text}
```""".strip()

    if context:
        common += f"\n\n此前已完成轮次：\n```markdown\n{context}\n```"

    step = event["step"]
    if step == "proposal":
        task = """
        请作为提案者，基于用户问题给出完整初稿。

        必须包含：
        1. 核心结论
        2. 关键依据
        3. 隐含假设
        4. 可能失败的地方
        5. 需要验证的数据

        要求：不要堆砌无关内容；不确定的地方直接标注。
        """
    elif step == "critic_review":
        target = latest or trace.get("initial_draft", "")
        task = f"""
        请作为反方审稿人，严格审查上一轮答案或用户提供的初稿。

        待审内容：
        ```markdown
        {target}
        ```

        输出格式：
        1. 最大问题
        2. 事实风险
        3. 逻辑漏洞
        4. 遗漏变量
        5. 需要重写的段落
        6. 你认为更稳的判断

        要求：只指出真正影响结论的问题；不要为了显得全面而列无关小毛病。
        """
    elif step == "primary_revision":
        task = """
        请作为修订者，逐条回应反方审稿意见，并输出修订版答案。

        对每条意见标记：
        - 接受
        - 部分接受
        - 反驳
        - 需要更多证据

        然后给出修订版答案。

        要求：不要无脑接受批评；如果反方意见不成立，请明确反驳。
        """
    elif step == "critic_final_review":
        task = """
        请作为最终复核人，检查修订版是否真正解决了前面的问题。

        输出格式：
        1. 已经修好的问题
        2. 仍然没有解决的问题
        3. 新出现的风险
        4. 是否建议继续一轮
        5. 如果到此为止，最终答案应如何收束
        """
    elif step == "judge_synthesis":
        task = """
        请作为裁判和主编，综合所有轮次，输出最终报告。

        要求：
        - 不要平均主义，不要和稀泥。
        - 明确保留哪些观点，剔除哪些观点。
        - 明确最大不确定性和仍需人工确认的数据。
        - 最终答案要能直接给用户使用。

        必须使用这个结构：
        # 最终结论
        # 原问题
        # 交叉审稿摘要
        # 关键分歧
        # 被剔除的弱观点
        # 保留下来的强观点
        # 最终答案
        # 仍需人工确认的数据
        # 下一步行动
        """
    else:
        raise SystemExit(f"未知步骤：{step}")

    return f"{common}\n\n{dedent(task).strip()}\n"


def write_next_prompt(task_dir: Path, trace: dict) -> dict | None:
    waiting = next((event for event in trace["events"] if event["status"] == "waiting"), None)
    if waiting is None:
        next_index = len(trace["events"]) + 1
        if next_index > len(trace["planned_steps"]):
            return None
        step = trace["planned_steps"][next_index - 1]
        waiting = {
            "index": next_index,
            "step": step,
            "role_label": ROLE_LABELS[step],
            "actor": actor_for_step(step, trace),
            "prompt_file": f"step-{next_index:02d}-{step_slug(step)}.prompt.md",
            "response_file": f"step-{next_index:02d}-{step_slug(step)}.response.md",
            "status": "waiting",
            "created_at": now_iso(),
        }
        trace["events"].append(waiting)

    prompt_text = prompt_for_step(task_dir, trace, waiting)
    prompt_path = task_dir / waiting["prompt_file"]
    prompt_path.write_text(prompt_text, encoding="utf-8")
    shutil.copyfile(prompt_path, task_dir / "next-prompt.md")
    trace["next_action"] = {
        "actor": waiting["actor"],
        "prompt_file": waiting["prompt_file"],
        "response_file": waiting["response_file"],
        "instruction": f"把 next-prompt.md 发给 {waiting['actor']}，将回答保存后用 ai-debate add 写回。",
    }
    return waiting


def actor_kind(actor: str) -> str | None:
    key = actor.strip().lower().replace(" ", "-")
    return CLI_ACTORS.get(key)


def supported_auto_actors(trace: dict) -> list[str]:
    actors = {trace["primary"], trace["critic"], trace["judge"]}
    return sorted(actor for actor in actors if actor_kind(actor))


def require_cli(binary: str) -> None:
    if shutil.which(binary) is None:
        raise ModelCallError(f"找不到命令：{binary}")


def run_model_cli(
    actor: str,
    prompt: str,
    output_path: Path,
    task_dir: Path,
    timeout: int,
) -> dict:
    kind = actor_kind(actor)
    if kind is None:
        raise ModelCallError(
            f"actor `{actor}` 暂不支持自动调用。请改用 codex/claude，或用 add 手动写回。"
        )

    if kind == "codex":
        return run_codex_cli(prompt, output_path, task_dir, timeout)
    if kind == "claude":
        return run_claude_cli(prompt, output_path, task_dir, timeout)
    raise ModelCallError(f"未知自动 actor 类型：{kind}")


def run_codex_cli(prompt: str, output_path: Path, task_dir: Path, timeout: int) -> dict:
    require_cli("codex")
    tmp_output = output_path.with_suffix(output_path.suffix + ".tmp")
    if tmp_output.exists():
        tmp_output.unlink()
    cmd = [
        "codex",
        "exec",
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
    result = subprocess.run(
        cmd,
        input=prompt,
        text=True,
        capture_output=True,
        cwd=task_dir,
        timeout=timeout,
    )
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
    output_path.write_text(output + "\n", encoding="utf-8")
    return {
        "adapter": "codex_exec",
        "command": printable_command(cmd),
        "stdout_tail": tail(result.stdout),
        "stderr_tail": tail(result.stderr),
    }


def run_claude_cli(prompt: str, output_path: Path, task_dir: Path, timeout: int) -> dict:
    require_cli("claude")
    cmd = [
        "claude",
        "-p",
        "--output-format",
        "text",
        "--no-session-persistence",
        "--permission-mode",
        "dontAsk",
        "--allowedTools=WebSearch,WebFetch",
    ]
    result = subprocess.run(
        cmd,
        input=prompt,
        text=True,
        capture_output=True,
        cwd=task_dir,
        timeout=timeout,
    )
    if result.returncode != 0:
        raise ModelCallError(format_process_error("claude", result))
    output = result.stdout.strip()
    if not output:
        raise ModelCallError("claude 返回为空。")
    output_path.write_text(output + "\n", encoding="utf-8")
    return {
        "adapter": "claude_print",
        "command": printable_command(cmd),
        "stdout_tail": tail(result.stdout),
        "stderr_tail": tail(result.stderr),
    }


def printable_command(cmd: list[str]) -> str:
    return " ".join('""' if part == "" else part for part in cmd)


def tail(text: str, limit: int = 1200) -> str:
    text = text.strip()
    if len(text) <= limit:
        return text
    return text[-limit:]


def format_process_error(name: str, result: subprocess.CompletedProcess[str]) -> str:
    return (
        f"{name} 调用失败，退出码 {result.returncode}。\n"
        f"stdout:\n{tail(result.stdout) or '(empty)'}\n\n"
        f"stderr:\n{tail(result.stderr) or '(empty)'}"
    )


def complete_waiting_event(task_dir: Path, trace: dict, waiting: dict, metadata: dict) -> dict | None:
    waiting["status"] = "completed"
    waiting["completed_at"] = now_iso()
    waiting["source"] = metadata
    next_event = write_next_prompt(task_dir, trace)
    if next_event is None:
        trace["status"] = "completed"
        trace["stop_reason"] = "planned_steps_completed"
        trace["next_action"] = {
            "instruction": "所有计划步骤已完成。运行 ai-debate synthesize 生成 final.md。",
        }
    save_trace(task_dir, trace)
    return next_event


def run_waiting_steps(task_dir: Path, trace: dict, timeout: int) -> None:
    while True:
        waiting = next((event for event in trace["events"] if event["status"] == "waiting"), None)
        if waiting is None:
            break
        actor = waiting["actor"]
        if actor_kind(actor) is None:
            save_trace(task_dir, trace)
            raise SystemExit(
                f"当前步骤需要 `{actor}`，它暂不支持自动调用。\n"
                f"你可以把 {task_dir / waiting['prompt_file']} 手动发给它，"
                f"再用 ./ai-debate add {task_dir} --file <answer.md> 继续。"
            )

        prompt_path = task_dir / waiting["prompt_file"]
        response_path = task_dir / waiting["response_file"]
        prompt = prompt_path.read_text(encoding="utf-8")
        print(f"[Step {waiting['index']:02d}] {waiting['role_label']} -> {actor}", flush=True)
        started_at = now_iso()
        try:
            metadata = run_model_cli(actor, prompt, response_path, task_dir, timeout)
        except subprocess.TimeoutExpired as exc:
            waiting["status"] = "failed"
            waiting["failed_at"] = now_iso()
            waiting["error"] = f"调用超时：{exc}"
            trace["status"] = "failed"
            trace["stop_reason"] = "model_call_timeout"
            save_trace(task_dir, trace)
            raise SystemExit(
                f"{actor} 调用超时。已保留任务目录：{task_dir}\n"
                f"可查看 prompt：{prompt_path}"
            ) from exc
        except ModelCallError as exc:
            waiting["status"] = "failed"
            waiting["failed_at"] = now_iso()
            waiting["error"] = str(exc)
            trace["status"] = "failed"
            trace["stop_reason"] = "model_call_failed"
            save_trace(task_dir, trace)
            raise SystemExit(
                f"{actor} 调用失败：\n{exc}\n\n"
                f"已保留任务目录：{task_dir}\n"
                f"可查看 prompt：{prompt_path}"
            ) from exc
        metadata["started_at"] = started_at
        metadata["finished_at"] = now_iso()
        complete_waiting_event(task_dir, trace, waiting, metadata)
        trace = load_trace(task_dir)

    command_synthesize(argparse.Namespace(task_dir=str(task_dir)))


def command_start(args: argparse.Namespace) -> int:
    task_dir, _, waiting = create_task(
        input_file=args.input_file,
        mode=args.mode,
        rounds=args.rounds,
        primary=args.primary,
        critic=args.critic,
        judge=args.judge or args.primary,
        output=args.output,
        slug=args.slug,
    )
    print_start_summary(task_dir, waiting)
    return 0


def command_run(args: argparse.Namespace) -> int:
    task_dir, trace, waiting = create_task(
        input_file=args.input_file,
        mode=args.mode,
        rounds=args.rounds,
        primary=args.primary,
        critic=args.critic,
        judge=args.judge or args.primary,
        output=args.output,
        slug=args.slug,
    )
    print(f"已创建任务：{task_dir}", flush=True)
    print(f"自动入口：{', '.join(supported_auto_actors(trace)) or '(none)'}", flush=True)
    if waiting:
        print(f"开始自动执行，共 {len(trace['planned_steps'])} 个步骤。", flush=True)
    run_waiting_steps(task_dir, trace, timeout=args.timeout)
    print(f"完成：{task_dir / 'final.md'}", flush=True)
    return 0


def command_auto(args: argparse.Namespace) -> int:
    task_dir = Path(args.task_dir).expanduser().resolve()
    trace = load_trace(task_dir)
    failed = next((event for event in trace["events"] if event["status"] == "failed"), None)
    if failed and args.retry_failed:
        failed["status"] = "waiting"
        failed.pop("failed_at", None)
        failed.pop("error", None)
        trace["status"] = "running"
        trace["stop_reason"] = ""
        save_trace(task_dir, trace)
        print(f"已重置失败步骤：Step {failed['index']:02d}", flush=True)

    print(f"继续自动执行：{task_dir}", flush=True)
    run_waiting_steps(task_dir, trace, timeout=args.timeout)
    print(f"完成：{task_dir / 'final.md'}", flush=True)
    return 0


def command_add(args: argparse.Namespace) -> int:
    task_dir = Path(args.task_dir).expanduser().resolve()
    response_path = Path(args.file).expanduser().resolve()
    if not response_path.exists():
        raise SystemExit(f"回答文件不存在：{response_path}")
    trace = load_trace(task_dir)
    waiting = next((event for event in trace["events"] if event["status"] == "waiting"), None)
    if waiting is None:
        raise SystemExit("当前没有等待写回的步骤。可以运行 ai-debate status 查看状态。")

    response_text = response_path.read_text(encoding="utf-8").strip()
    if not response_text:
        raise SystemExit("回答文件为空。")

    (task_dir / waiting["response_file"]).write_text(response_text + "\n", encoding="utf-8")
    next_event = complete_waiting_event(
        task_dir,
        trace,
        waiting,
        {"adapter": "manual_file", "source_file": str(response_path)},
    )

    if next_event is None:
        print(f"已写回：{waiting['response_file']}")
        print(f"所有步骤已完成。下一步：./ai-debate synthesize {task_dir}")
    else:
        print(f"已写回：{waiting['response_file']}")
        print(f"下一步：把 {task_dir / 'next-prompt.md'} 发给 {next_event['actor']}")
        print(f"拿到回答后保存成 md，再运行：./ai-debate add {task_dir} --file <answer.md>")
    return 0


def command_status(args: argparse.Namespace) -> int:
    task_dir = Path(args.task_dir).expanduser().resolve()
    trace = load_trace(task_dir)
    print(f"任务：{trace['task_id']}")
    print(f"状态：{trace['status']}")
    print(f"模式：{trace['mode']}")
    print("")
    for event in trace["events"]:
        marker = "✓" if event["status"] == "completed" else "…"
        print(
            f"{marker} Step {event['index']:02d} {event['role_label']} "
            f"-> {event['actor']} ({event['status']})"
        )
    next_action = trace.get("next_action", {}).get("instruction")
    if next_action:
        print("")
        print(f"下一步：{next_action}")
        if trace.get("status") != "completed" and (task_dir / "next-prompt.md").exists():
            print(f"当前 prompt：{task_dir / 'next-prompt.md'}")
    return 0


def command_list(args: argparse.Namespace) -> int:
    base_dir = Path(args.output).expanduser().resolve() if args.output else DEFAULT_DEBATES_DIR
    if not base_dir.exists():
        print(f"暂无任务：{base_dir}")
        return 0
    task_dirs = sorted((p for p in base_dir.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    for task_dir in task_dirs[: args.limit]:
        trace_path = task_dir / "trace.json"
        status = "unknown"
        mode = "unknown"
        if trace_path.exists():
            try:
                trace = json.loads(trace_path.read_text(encoding="utf-8"))
                status = trace.get("status", "unknown")
                mode = trace.get("mode", "unknown")
            except json.JSONDecodeError:
                status = "broken-trace"
        print(f"{task_dir.name}\t{mode}\t{status}")
    return 0


def command_synthesize(args: argparse.Namespace) -> int:
    task_dir = Path(args.task_dir).expanduser().resolve()
    trace = load_trace(task_dir)
    judge_response = ""
    for event in reversed(trace["events"]):
        if event["step"] == "judge_synthesis" and event["status"] == "completed":
            judge_response = (task_dir / event["response_file"]).read_text(encoding="utf-8").strip()
            break

    if judge_response:
        final = judge_response
    else:
        final = fallback_final_report(task_dir, trace)

    header = dedent(
        f"""
        <!--
        Generated by AI Debate Desk demo.
        Task: {trace['task_id']}
        Generated at: {now_iso()}
        Source trace: trace.json
        -->

        """
    ).lstrip()
    (task_dir / "final.md").write_text(header + final.strip() + "\n", encoding="utf-8")
    trace["status"] = "completed"
    trace["files"] = {"final": "final.md", "trace": "trace.json", "input": "input.md"}
    trace["next_action"] = {
        "instruction": f"final.md 已生成：{task_dir / 'final.md'}",
    }
    save_trace(task_dir, trace)
    print(f"已生成 final.md：{task_dir / 'final.md'}")
    return 0


def fallback_final_report(task_dir: Path, trace: dict) -> str:
    input_text = (task_dir / "input.md").read_text(encoding="utf-8").strip()
    context = completed_context(task_dir, trace) or "暂无已完成轮次。"
    return dedent(
        f"""
        # 最终结论

        尚未写回裁判模型的综合结果；以下是基于当前已完成轮次生成的整理模板。

        # 原问题

        ```markdown
        {input_text}
        ```

        # 交叉审稿摘要

        ```markdown
        {context}
        ```

        # 关键分歧

        待裁判模型综合。

        # 被剔除的弱观点

        待裁判模型综合。

        # 保留下来的强观点

        待裁判模型综合。

        # 最终答案

        待裁判模型综合。

        # 仍需人工确认的数据

        待裁判模型综合。

        # 下一步行动

        1. 将 `next-prompt.md` 发给裁判模型。
        2. 将裁判模型回答写回后重新运行 `ai-debate synthesize`。
        """
    ).strip()


def print_start_summary(task_dir: Path, waiting: dict | None) -> None:
    print(f"已创建任务：{task_dir}")
    print(f"输入备份：{task_dir / 'input.md'}")
    print(f"过程记录：{task_dir / 'trace.json'}")
    if waiting:
        print("")
        print(f"下一步：把 {task_dir / 'next-prompt.md'} 发给 {waiting['actor']}")
        print(f"拿到回答后保存成 md，再运行：./ai-debate add {task_dir} --file <answer.md>")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ai-debate", description="AI Debate Desk CLI relay and automation")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="自动调用 Codex/Claude Code 完成交叉审稿并生成 final.md")
    run.add_argument("input_file")
    run.add_argument("--mode", choices=sorted(MODE_FOCUS), default="general")
    run.add_argument("--rounds", type=int, default=1, help="批评/修订循环次数，默认 1")
    run.add_argument("--primary", default="codex", help="主回答入口名称，默认 codex")
    run.add_argument("--critic", default="claude", help="反方审稿入口名称，默认 claude")
    run.add_argument("--judge", default="codex", help="裁判入口名称，默认 codex")
    run.add_argument("--output", default=str(DEFAULT_DEBATES_DIR))
    run.add_argument("--slug", default="")
    run.add_argument("--timeout", type=int, default=900, help="单次模型调用超时秒数，默认 900")
    run.set_defaults(func=command_run)

    auto = sub.add_parser("auto", help="从现有任务的等待步骤继续自动执行")
    auto.add_argument("task_dir")
    auto.add_argument("--timeout", type=int, default=900, help="单次模型调用超时秒数，默认 900")
    auto.add_argument(
        "--no-retry-failed",
        dest="retry_failed",
        action="store_false",
        help="不要自动重试最近失败步骤",
    )
    auto.set_defaults(func=command_auto, retry_failed=True)

    start = sub.add_parser("start", help="创建交叉审稿任务并生成第一轮 prompt")
    start.add_argument("input_file")
    start.add_argument("--mode", choices=sorted(MODE_FOCUS), default="general")
    start.add_argument("--rounds", type=int, default=1, help="批评/修订循环次数，默认 1")
    start.add_argument("--primary", default="chatgpt", help="主回答入口名称，默认 chatgpt")
    start.add_argument("--critic", default="claude", help="反方审稿入口名称，默认 claude")
    start.add_argument("--judge", default="codex", help="裁判入口名称，默认 codex")
    start.add_argument("--output", default=str(DEFAULT_DEBATES_DIR))
    start.add_argument("--slug", default="")
    start.set_defaults(func=command_start)

    add = sub.add_parser("add", help="写回当前等待步骤的模型回答，并生成下一轮 prompt")
    add.add_argument("task_dir")
    add.add_argument("--file", required=True, help="模型回答 Markdown 文件")
    add.set_defaults(func=command_add)

    status = sub.add_parser("status", help="查看任务状态和下一步")
    status.add_argument("task_dir")
    status.set_defaults(func=command_status)

    list_cmd = sub.add_parser("list", help="查看最近任务")
    list_cmd.add_argument("--output", default=str(DEFAULT_DEBATES_DIR))
    list_cmd.add_argument("--limit", type=int, default=20)
    list_cmd.set_defaults(func=command_list)

    synth = sub.add_parser("synthesize", help="基于裁判回答或已有轮次生成 final.md")
    synth.add_argument("task_dir")
    synth.set_defaults(func=command_synthesize)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
