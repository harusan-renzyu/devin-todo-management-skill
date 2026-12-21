#!/usr/bin/env python3
"""File-backed session todos (durable-todos skill).

- PostToolUse(todo_write): appends one JSONL event per call to
  ~/.config/devin/todos/<session_id>.jsonl — {"v":1,"ts","session","todos"}.
  Append-only, so every state change is timestamped and nothing is lost.
- SessionStart / PostCompaction: reads the LAST event for this session and
  injects the todo list back into context as additionalContext.

JSONL is chosen over markdown so the log is directly queryable with
jq/grep/python: filter by status, search contents, and derive per-item
completion times ("when was this done?").
"""

import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone

TODO_DIR = os.environ.get(
    "DURABLE_TODOS_DIR",
    os.path.expanduser("~/.config/devin/todos"),
)
JST = timezone(timedelta(hours=9))


def todos_path(session_id):
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", session_id or "unknown")
    return os.path.join(TODO_DIR, f"{safe}.jsonl")


def emit(obj):
    sys.stdout.write(json.dumps(obj, ensure_ascii=False))
    sys.exit(0)


def handle_post_tool_use(payload):
    if payload.get("tool_name") != "todo_write":
        return
    todos = (payload.get("tool_input") or {}).get("todos") or []
    if not isinstance(todos, list):
        return
    sid = payload.get("session_id") or "unknown"
    clean = [
        {
            "content": str(t.get("content", "")).replace("\n", " ").strip(),
            "status": t.get("status") or "pending",
        }
        for t in todos
        if isinstance(t, dict)
    ]
    event = {
        "v": 1,
        "ts": datetime.now(JST).isoformat(timespec="seconds"),
        "session": sid,
        "todos": clean,
    }
    path = todos_path(sid)
    os.makedirs(TODO_DIR, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return  # silent success


def last_event(path):
    """Return the last parseable JSONL event, or None."""
    last = None
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    last = json.loads(line)
                except json.JSONDecodeError:
                    continue
    except OSError:
        return None
    return last


ID_PREFIX = re.compile(r"^\[([A-Za-z0-9_-]+)\]\s*(.*)$")


def plan_summary(path):
    """If a .plan.json sits next to the jsonl, return a blocked-task line."""
    plan_path = re.sub(r"\.jsonl$", ".plan.json", path)
    try:
        with open(plan_path, encoding="utf-8") as f:
            plan = json.load(f)
        tasks = plan.get("tasks") if isinstance(plan, dict) else None
        if not tasks:
            return ""
    except (OSError, json.JSONDecodeError):
        return ""
    # statuses by task id from the last event's todos
    status = {}
    for t in (last_event(path) or {}).get("todos", []):
        m = ID_PREFIX.match(t.get("content", "") or "")
        if m:
            status[m.group(1)] = t.get("status", "pending")
    blocked = []
    for task in tasks:
        tid = task.get("id")
        deps = task.get("depends_on") or []
        if tid and status.get(tid) != "completed" and any(
            status.get(d) != "completed" for d in deps
        ):
            blocked.append(f"{tid}({task.get('title','')})")
    if not blocked:
        return f"planあり: {len(tasks)}タスク、ブロック中なし"
    return f"planあり: {len(tasks)}タスク、ブロック中: {', '.join(blocked)}"


def handle_inject(payload):
    sid = payload.get("session_id") or "unknown"
    path = todos_path(sid)
    event = last_event(path)
    if not event or not event.get("todos"):
        return  # no history or empty list -> nothing to inject
    todos = event["todos"]
    items = "\n".join(
        f"  [{t.get('status', 'pending')}] {t.get('content', '')}" for t in todos
    )
    summary = plan_summary(path)
    hook_event = payload.get("hook_event_name", "")
    emit({
        "hookSpecificOutput": {
            "hookEventName": hook_event,
            "additionalContext": (
                "[タスクリスト復元] JSONLログの最新イベントからタスク状態を"
                "再注入します。\n"
                f"ファイル: {path}\n{items}\n"
                + (summary + "\n" if summary else "")
                + "todo_writeの表示と食い違う場合はtodo_writeを正としてください。"
                "タスク状態や依存関係が不明な時はこのファイルと"
                "同階層の .plan.json を読み直してください。"
            ),
        }
    })


def main():
    try:
        payload = json.load(sys.stdin)
    except Exception:
        payload = {}
    event = payload.get("hook_event_name", "")
    if event == "PostToolUse":
        handle_post_tool_use(payload)
    elif event in ("SessionStart", "PostCompaction"):
        handle_inject(payload)
    sys.exit(0)


if __name__ == "__main__":
    main()
