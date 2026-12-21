#!/usr/bin/env python3
"""Query the durable-todos JSONL logs (+ optional .plan.json structure).

Usage:
  todo_query.py [session_id|file.jsonl] [--status S] [--contains TEXT]
                [--track NAME] [--blocked] [--graph] [--history]

With no session argument, uses the most recently modified log in
~/.config/devin/todos/.

Two files per session:
  <session>.jsonl       hook-appended events: {"ts","todos":[{content,status}]}
  <session>.plan.json   agent-authored structure (optional):
    {"v":1,"tracks":[...],"tasks":[{"id","title","track","depends_on":[...]}]}

Todo items join to plan tasks by leading "[ID]" in content
(e.g. "[A] データ収集"), or by an exact "todo" field on the task.
"""

import argparse
import json
import os
import re
import sys

TODO_DIR = os.environ.get(
    "DURABLE_TODOS_DIR",
    os.path.expanduser("~/.config/devin/todos"),
)

ID_PREFIX = re.compile(r"^\[([A-Za-z0-9_-]+)\]\s*(.*)$")


def resolve_path(arg):
    if not arg:
        files = [
            os.path.join(TODO_DIR, f)
            for f in os.listdir(TODO_DIR)
            if f.endswith(".jsonl")
        ] if os.path.isdir(TODO_DIR) else []
        if not files:
            sys.exit("no todo logs found in " + TODO_DIR)
        return max(files, key=os.path.getmtime)
    if os.path.exists(arg):
        return arg
    candidate = os.path.join(
        TODO_DIR, arg if arg.endswith(".jsonl") else arg + ".jsonl"
    )
    if os.path.exists(candidate):
        return candidate
    sys.exit(f"no todo log for session '{arg}' (looked at {candidate})")


def plan_path_for(jsonl_path):
    return re.sub(r"\.jsonl$", ".plan.json", jsonl_path)


def load_events(path):
    events = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    return events


def load_plan(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return None


def plan_problems(plan):
    """Structural validation — mirrors taskctl.py checks. Returns warnings."""
    problems = []
    ids = [t.get("id") for t in plan.get("tasks", [])]
    idset = set(ids)
    if len(idset) != len(ids):
        problems.append("duplicate task ids in plan")
    for t in plan.get("tasks", []):
        tid = t.get("id", "?")
        for d in t.get("depends_on") or []:
            if d == tid:
                problems.append(f"{tid}: depends on itself")
            elif d not in idset:
                problems.append(f"{tid}: depends on unknown id {d!r}")
    deps = {t.get("id"): [d for d in (t.get("depends_on") or []) if d in idset]
            for t in plan.get("tasks", [])}
    color = {}

    def dfs(u, stack):
        color[u] = 1
        for v in deps.get(u, []):
            if color.get(v) == 1:
                problems.append("dependency cycle: " + " -> ".join(stack + [u, v]))
                return True
            if color.get(v, 0) == 0 and dfs(v, stack + [u]):
                return True
        color[u] = 2
        return False

    for i in idset:
        if color.get(i, 0) == 0:
            dfs(i, [])
    return problems


def todo_task_id(content):
    m = ID_PREFIX.match(content or "")
    return m.group(1) if m else None


def completed_ats(events):
    """content -> last ts the item transitioned into 'completed'."""
    done = {}
    prev = {}
    for ev in events:
        for t in ev.get("todos", []):
            k = t.get("content", "")
            st = t.get("status", "pending")
            if st == "completed" and prev.get(k) != "completed":
                done[k] = ev.get("ts", "")
            prev[k] = st
    return done


def transitions(events):
    """content -> [(ts, status), ...] for every observed status."""
    hist = {}
    prev = {}
    for ev in events:
        for t in ev.get("todos", []):
            k = t.get("content", "")
            st = t.get("status", "pending")
            if prev.get(k) != st:
                hist.setdefault(k, []).append((ev.get("ts", ""), st))
                prev[k] = st
    return hist


def match_todo(task, todos_by_content, todos_by_id):
    """Find the live todo for a plan task. Exact matches only —
    fuzzy title matching was removed because it could silently
    join the wrong todo."""
    if task.get("todo") in todos_by_content:
        t = todos_by_content[task["todo"]]
        return task["todo"], t.get("status", "pending")
    tid = task.get("id")
    if tid in todos_by_id:
        return todos_by_id[tid]
    title = task.get("title", "")
    if title in todos_by_content:
        return title, todos_by_content[title]
    return None


def build_state(events, plan):
    """Merge live todos with plan structure.

    Returns (rows, unplanned):
      rows: [{id,title,track,status,done_at,blocked_by,blocks}]
      unplanned: [(content,status,done_at)] for todos with no plan task
    """
    last_todos = events[-1].get("todos", []) if events else []
    done = completed_ats(events)
    todos_by_content = {t.get("content", ""): t.get("status", "pending")
                        for t in last_todos}
    todos_by_id = {}
    for t in last_todos:
        tid = todo_task_id(t.get("content", ""))
        if tid:
            todos_by_id[tid] = (t.get("content", ""), t.get("status", "pending"))

    tasks = plan.get("tasks", []) if plan else []
    status_of = {}   # task id -> status
    rows = []
    for task in tasks:
        tid = task.get("id", "?")
        m = match_todo(task, todos_by_content, todos_by_id)
        status = m[1] if m else "missing"
        status_of[tid] = status
        rows.append({
            "id": tid,
            "title": task.get("title", ""),
            "track": task.get("track", "-"),
            "status": status,
            "done_at": done.get(m[0], "-") if m else "-",
            "depends_on": task.get("depends_on", []) or [],
        })
    for r in rows:
        r["blocked_by"] = [d for d in r["depends_on"] if status_of.get(d) != "completed"]
        r["blocks"] = [o["id"] for o in rows if r["id"] in o["depends_on"]]

    planned_contents = set()
    for task in tasks:
        m = match_todo(task, todos_by_content, todos_by_id)
        if m:
            planned_contents.add(m[0])
    unplanned = [
        (t.get("content", ""), t.get("status", "pending"), done.get(t.get("content", ""), "-"))
        for t in last_todos
        if t.get("content", "") not in planned_contents
        and not todo_task_id(t.get("content", ""))
    ]
    return rows, unplanned, status_of


def critical_path(rows, status_of):
    """Longest dependency chain (uncompleted-aware): returns list of ids."""
    by_id = {r["id"]: r for r in rows}
    memo = {}

    def height(tid, seen):
        if tid in memo:
            return memo[tid]
        if tid in seen or tid not in by_id:
            return 0
        deps = by_id[tid]["depends_on"]
        if not deps:
            memo[tid] = 1
            return 1
        memo[tid] = 1 + max(height(d, seen | {tid}) for d in deps)
        return memo[tid]

    if not rows:
        return []
    start = max(rows, key=lambda r: height(r["id"], set()))
    # walk the heaviest chain from the top
    chain = [start["id"]]
    cur = start
    while cur["depends_on"]:
        nxt = max(cur["depends_on"], key=lambda d: height(d, set()))
        chain.append(nxt)
        cur = by_id.get(nxt)
        if not cur:
            break
    return list(reversed(chain))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session", nargs="?")
    ap.add_argument("--status", choices=["pending", "in_progress", "completed", "missing"])
    ap.add_argument("--contains", help="substring filter on title/content")
    ap.add_argument("--track", help="only this track")
    ap.add_argument("--blocked", action="store_true",
                    help="only tasks that cannot start yet (deps incomplete)")
    ap.add_argument("--graph", action="store_true",
                    help="show dependency edges + bottleneck summary")
    ap.add_argument("--history", action="store_true")
    args = ap.parse_args()

    path = resolve_path(args.session)
    events = load_events(path)
    if not events:
        sys.exit(f"no events in {path}")
    plan = load_plan(plan_path_for(path))
    done = completed_ats(events)

    if plan:
        for p in plan_problems(plan):
            print(f"WARNING(plan): {p}", file=sys.stderr)

    if args.history:
        hist = transitions(events)
        for content, tl in hist.items():
            if args.contains and args.contains not in content:
                continue
            print(content)
            for ts, st in tl:
                print(f"  {ts}  -> {st}")
        return

    if plan:
        rows, unplanned, status_of = build_state(events, plan)
        show_planned(args, path, events, rows, unplanned, status_of)
    else:
        show_flat(args, path, events, done)


def show_flat(args, path, events, done):
    current = events[-1].get("todos", [])
    rows = []
    for t in current:
        content = t.get("content", "")
        st = t.get("status", "pending")
        if args.status and st != args.status:
            continue
        if args.contains and args.contains not in content:
            continue
        rows.append((st, done.get(content, "-"), content))
    print(f"# {os.path.basename(path)}  (last event: {events[-1].get('ts','?')})")
    order = {"in_progress": 0, "pending": 1, "completed": 2}
    for st, done_ts, content in sorted(rows, key=lambda r: (order.get(r[0], 9), r[2])):
        mark = {"pending": "[ ]", "in_progress": "[~]", "completed": "[x]"}.get(st, "[ ]")
        print(f"{mark} {st:<11} done_at={done_ts}  {content}")


def show_planned(args, path, events, rows, unplanned, status_of):
    print(f"# {os.path.basename(path)}  plan={os.path.basename(plan_path_for(path))}"
          f"  (last event: {events[-1].get('ts','?')})")

    def keep(r):
        if args.status and r["status"] != args.status:
            return False
        if args.track and r["track"] != args.track:
            return False
        if args.blocked and not r["blocked_by"]:
            return False
        text = f"{r['id']} {r['title']}"
        if args.contains and args.contains not in text:
            return False
        return True

    shown = [r for r in rows if keep(r)]
    tracks = []
    for r in shown:
        if r["track"] not in tracks:
            tracks.append(r["track"])
    for trk in tracks:
        group = [r for r in shown if r["track"] == trk]
        print(f"\n## track: {trk}")
        order = {"in_progress": 0, "pending": 1, "missing": 2, "completed": 3}
        for r in sorted(group, key=lambda r: (order.get(r["status"], 9), r["id"])):
            mark = {"pending": "[ ]", "in_progress": "[~]",
                    "completed": "[x]", "missing": "[?]"}.get(r["status"], "[ ]")
            dep = f"  waits:[{','.join(r['blocked_by'])}]" if r["blocked_by"] else ""
            blk = f"  blocks:[{','.join(r['blocks'])}]" if r["blocks"] else ""
            print(f"{mark} {r['id']:<4} {r['status']:<11} done_at={r['done_at']}"
                  f"  {r['title']}{dep}{blk}")

    if unplanned and not (args.status or args.track or args.blocked or args.contains):
        print("\n## (unplanned todos)")
        for content, st, dt in unplanned:
            print(f"    {st:<11} done_at={dt}  {content}")

    if args.graph or args.blocked:
        print_graph(rows, status_of)


def print_graph(rows, status_of):
    blocked = [r for r in rows if r["blocked_by"] and r["status"] != "completed"]
    chain = critical_path(rows, status_of)
    print("\n## dependency graph")
    for r in rows:
        if r["depends_on"]:
            print(f"    {','.join(r['depends_on'])} -> {r['id']}  ({r['title']})")
        else:
            print(f"    {r['id']}  ({r['title']})  [no deps]")
    print(f"critical path ({len(chain)}): {' -> '.join(chain)}")
    # bottleneck = tasks on critical path that are not completed
    todo_on_cp = [t for t in chain if status_of.get(t) != "completed"]
    print("bottleneck (critical path, unfinished): "
          + (" -> ".join(todo_on_cp) if todo_on_cp else "none"))
    if blocked:
        print("currently blocked: "
              + "; ".join(f"{r['id']} waits {','.join(r['blocked_by'])}" for r in blocked))


if __name__ == "__main__":
    main()
