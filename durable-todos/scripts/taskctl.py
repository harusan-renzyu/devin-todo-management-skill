#!/usr/bin/env python3
"""Validated writer/reader for durable-todos .plan.json files.

plan.json is structure (ids, tracks, depends_on); the .jsonl log is
status. This CLI is the ONLY supported way to mutate plan.json — it
validates unique ids, dependency targets, and acyclicity before every
atomic write, so the file never contains a broken graph.

Usage:
  taskctl.py <session> add <ID> "<title>" [--track T] [--depends A,B] [--todo "content"]
  taskctl.py <session> update <ID> [--title T] [--track T] [--depends A,B] [--todo S]
  taskctl.py <session> rm <ID>
  taskctl.py <session> show
  taskctl.py <session> check

<session> may be a session id, a .jsonl/.plan.json path, or omitted to
use the newest plan file in the todo dir.
"""

import argparse
import json
import os
import re
import sys
import tempfile

TODO_DIR = os.environ.get(
    "DURABLE_TODOS_DIR",
    os.path.expanduser("~/.config/devin/todos"),
)
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")


def resolve_plan(arg):
    if not arg:
        files = [
            os.path.join(TODO_DIR, f)
            for f in os.listdir(TODO_DIR)
            if f.endswith(".plan.json")
        ] if os.path.isdir(TODO_DIR) else []
        if not files:
            sys.exit("no plan files in " + TODO_DIR)
        return max(files, key=os.path.getmtime)
    if os.path.exists(arg):
        return arg if arg.endswith(".plan.json") else re.sub(r"\.jsonl$", ".plan.json", arg)
    return os.path.join(
        TODO_DIR, arg if arg.endswith(".plan.json") else arg + ".plan.json"
    )


def load_plan(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"v": 1, "tracks": [], "tasks": []}
    except json.JSONDecodeError as e:
        sys.exit(f"plan file is not valid JSON: {e}")
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        sys.exit("plan file must be an object with a 'tasks' list")
    data.setdefault("tracks", [])
    return data


def save_plan(path, plan):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(plan, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def find_task(plan, tid):
    for t in plan["tasks"]:
        if t.get("id") == tid:
            return t
    return None


def validate(plan):
    """Return list of problems; empty = valid."""
    problems = []
    seen = set()
    ids = set()
    for t in plan["tasks"]:
        tid = t.get("id", "")
        if not ID_RE.match(str(tid)):
            problems.append(f"bad id {tid!r} (allowed: A-Za-z0-9_- up to 32 chars)")
        if tid in seen:
            problems.append(f"duplicate id {tid!r}")
        seen.add(tid)
        ids.add(tid)
    for t in plan["tasks"]:
        tid = t.get("id", "?")
        for d in t.get("depends_on") or []:
            if d == tid:
                problems.append(f"{tid}: depends on itself")
            elif d not in ids:
                problems.append(f"{tid}: depends on unknown id {d!r}")
    # cycle check (DFS)
    deps = {t.get("id"): [d for d in (t.get("depends_on") or []) if d in ids]
            for t in plan["tasks"]}
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {i: WHITE for i in ids}

    def dfs(u, stack):
        color[u] = GRAY
        for v in deps.get(u, []):
            if color.get(v) == GRAY:
                problems.append("dependency cycle: " + " -> ".join(stack + [u, v]))
                return True
            if color.get(v) == WHITE and dfs(v, stack + [u]):
                return True
        color[u] = BLACK
        return False

    for i in list(ids):
        if color[i] == WHITE:
            dfs(i, [])
    return problems


def parse_depends(s):
    if not s:
        return []
    return [d.strip() for d in s.split(",") if d.strip()]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("session", nargs="?")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add")
    p_add.add_argument("id")
    p_add.add_argument("title")
    p_add.add_argument("--track", default="-")
    p_add.add_argument("--depends", default="")
    p_add.add_argument("--todo", default=None)

    p_upd = sub.add_parser("update")
    p_upd.add_argument("id")
    p_upd.add_argument("--title")
    p_upd.add_argument("--track")
    p_upd.add_argument("--depends")
    p_upd.add_argument("--todo")

    p_rm = sub.add_parser("rm")
    p_rm.add_argument("id")

    sub.add_parser("show")
    sub.add_parser("check")
    args = ap.parse_args()

    path = resolve_plan(args.session)
    plan = load_plan(path)

    if args.cmd == "add":
        if find_task(plan, args.id):
            sys.exit(f"id {args.id!r} already exists (use update)")
        task = {
            "id": args.id,
            "title": args.title,
            "track": args.track,
            "depends_on": parse_depends(args.depends),
        }
        if args.todo is not None:
            task["todo"] = args.todo
        plan["tasks"].append(task)
        if args.track != "-" and args.track not in plan["tracks"]:
            plan["tracks"].append(args.track)

    elif args.cmd == "update":
        task = find_task(plan, args.id)
        if not task:
            sys.exit(f"no task {args.id!r}")
        if args.title is not None:
            task["title"] = args.title
        if args.track is not None:
            task["track"] = args.track
            if args.track not in plan["tracks"]:
                plan["tracks"].append(args.track)
        if args.depends is not None:
            task["depends_on"] = parse_depends(args.depends)
        if args.todo is not None:
            task["todo"] = args.todo
        # also drop deps pointing at a removed/renamed id? keep simple: validate catches it

    elif args.cmd == "rm":
        before = len(plan["tasks"])
        plan["tasks"] = [t for t in plan["tasks"] if t.get("id") != args.id]
        if len(plan["tasks"]) == before:
            sys.exit(f"no task {args.id!r}")
        # remove dangling dep references
        for t in plan["tasks"]:
            t["depends_on"] = [d for d in (t.get("depends_on") or []) if d != args.id]

    elif args.cmd == "show":
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return

    elif args.cmd == "check":
        problems = validate(plan)
        if problems:
            for p in problems:
                print("PROBLEM:", p)
            sys.exit(1)
        print(f"OK: {len(plan['tasks'])} tasks, no problems")
        return

    problems = validate(plan)
    if problems:
        for p in problems:
            print("VALIDATION FAILED:", p, file=sys.stderr)
        sys.exit(1)
    save_plan(path, plan)
    print(f"saved {path} ({len(plan['tasks'])} tasks)")


if __name__ == "__main__":
    main()
