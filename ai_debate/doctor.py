from __future__ import annotations

import argparse
import json
import sys

from ai_debate.model_registry import all_model_statuses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check local CLI and API model readiness.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    parser.add_argument("--smoke", action="store_true", help="Run a real minimal model call for configured models.")
    parser.add_argument("--include-disabled", action="store_true", help="Include disabled models from config.")
    args = parser.parse_args(argv)

    report = all_model_statuses(smoke=args.smoke, include_disabled=args.include_disabled)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print_human_report(report)

    ready_count = sum(1 for item in report["models"] if item.get("ready"))
    return 0 if ready_count else 2


def print_human_report(report: dict) -> None:
    print("AI Debate Chat Doctor")
    print(f"Checked at: {report.get('checked_at')}")
    print(f"Smoke test: {'yes' if report.get('smoke') else 'no'}")
    print()
    for item in report.get("models", []):
        status = item.get("status", "unknown")
        ready = "ready" if item.get("ready") else "not ready"
        label = item.get("label") or item.get("id")
        model = item.get("runtime_model") or "-"
        source = item.get("runtime_model_source") or item.get("source") or "-"
        detail = item.get("detail") or "-"
        print(f"- {label} ({item.get('id')})")
        print(f"  type: {item.get('type')}  status: {status}  {ready}")
        print(f"  model: {model}")
        print(f"  source: {source}")
        if item.get("command"):
            print(f"  command: {item.get('command')}")
        if item.get("api_key_env"):
            print(f"  api_key_env: {item.get('api_key_env')}")
        print(f"  detail: {detail}")
        print()

    ready_count = sum(1 for item in report.get("models", []) if item.get("ready"))
    print(f"Ready models: {ready_count}")
    if not ready_count:
        print("No ready model found. Configure Codex, Claude Code, or an API model before starting chat.")


if __name__ == "__main__":
    raise SystemExit(main())
