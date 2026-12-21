---
name: durable-todos
description: File-backed, machine-queryable session task lists that survive context compaction — including parallel tracks and dependency (wait-for) relations. Use when managing multi-step work with todo_write, when running parallel work streams or subagents, when a task cannot start until others finish, when resuming a session, or after context compaction. Every todo_write call appends a timestamped JSONL event to ~/.config/devin/todos/<session>.jsonl; structure lives in <session>.plan.json.
---

# Durable Todos

## Files per session (`~/.config/devin/todos/`)

| File | Written by | Holds |
|---|---|---|
| `<session>.jsonl` | PostToolUse hook (automatic) | live status — one event per `todo_write` call: `{"v":1,"ts","session","todos":[{content,status}]}` |
| `<session>.plan.json` | `scripts/taskctl.py` ONLY | structure — task ids, tracks (parallel lanes), `depends_on` |

`todo_write` stays the source of truth for *status*. `.plan.json` is the
source of truth for *structure*. Both survive compaction because they are
files, not context.

**Never hand-edit plan.json.** Write it through `taskctl.py`, which
validates unique ids, dependency targets, and acyclicity before every
atomic write — a broken graph cannot be saved:

```bash
T=~/.config/devin/skills/durable-todos/scripts/taskctl.py
python3 $T <session> add A "データ収集" --track research
python3 $T <session> add B "UIモック"     --track impl
python3 $T <session> add C "統合レポート" --track main --depends A,B
python3 $T <session> update C --depends A
python3 $T <session> rm B
python3 $T <session> show|check
```

## plan.json format

```json
{
  "v": 1,
  "tracks": ["research", "impl", "main"],
  "tasks": [
    {"id": "A", "title": "データ収集", "track": "research", "depends_on": []},
    {"id": "B", "title": "UIモック", "track": "impl",   "depends_on": []},
    {"id": "C", "title": "統合レポート", "track": "main", "depends_on": ["A", "B"]}
  ]
}
```

- `id`: short unique id (A, B, C1, ...). Use it as a `[ID]` prefix in the
  todo content — `"[A] データ収集"` — so status joins to the plan task.
  (An exact `"todo"` field on the task also works as an explicit match.
  Matching is exact-only — no fuzzy title matching.)
- `track`: parallel work lane. A and B above run in parallel; C is the
  join point that cannot start until both finish.
- `depends_on`: task ids that must be `completed` before this one can
  start. The query flags any task with unfinished deps as **blocked**.

Write the plan file when work has parallel lanes or wait-for relations;
skip it for flat lists (the query falls back to the plain view). If a
plan file exists but was hand-broken (dup ids, unknown deps, cycles), the
query prints `WARNING(plan):` lines — fix with `taskctl.py`.

## Querying

```bash
Q=~/.config/devin/skills/durable-todos/scripts/todo_query.py

python3 $Q <session>                    # merged view: tracks, waits/blocks, done_at
python3 $Q <session> --blocked          # only tasks that cannot start yet
python3 $Q <session> --graph            # dependency edges + critical path + bottlenecks
python3 $Q <session> --track research   # one parallel lane only
python3 $Q <session> --status completed # status filter
python3 $Q <session> --history          # per-item status timeline
python3 $Q <session> --contains keyword # text search
```

Raw access also works — the log is plain JSONL:

```bash
tail -1 ~/.config/devin/todos/<session>.jsonl | jq '.todos'
grep -i keyword ~/.config/devin/todos/<session>.jsonl
```

## Manual mode — sessions where hooks are not loaded

Lifecycle hooks bind at session start. If this skill (or the hooks) was
installed **mid-session**, the PostToolUse mirror is NOT active: the
`.jsonl` will not update by itself. Detect it once — after your first
`todo_write`, check whether `~/.config/devin/todos/<session>.jsonl` was
just created/updated. If not, append events manually after **every**
`todo_write`:

```bash
python3 ~/.config/devin/skills/durable-todos/scripts/todo_sync.py record \
  --todos '[{"content":"...","status":"..."}, ...]'
```

- Pass the same todos array you gave `todo_write` (JSON array of
  `{"content","status"}`). Session id is auto-detected from the newest
  transcript; add `--session <id>` to override.
- The recorder **skips events identical to the last one**, so it is safe
  to keep running it even if the hook turns out to be active — no
  duplicates are written. Once you confirm the file updates by itself,
  you can stop calling `record` for that session.
- `todo_query.py` and `taskctl.py` work without hooks — they only read
  files. With no session argument they use the newest log/plan.

## Recovery

`SessionStart`/`PostCompaction` hooks re-inject the last event's todos plus
a blocked-task summary when a plan exists. If state looks wrong after
compaction, read the session's `.jsonl` (newest mtime) and `.plan.json`,
then restore via `todo_write`. The log is append-only — never hand-edit
lines; change tasks through `todo_write`.

## Why JSONL + plan.json, not markdown

Markdown renders but cannot answer "when was this done", filter by field,
or express "C waits for A and B". JSONL gives timestamped, greppable events;
plan.json gives explicit structure. Together they cover status, history,
parallelism, and bottlenecks — all outside the context window.
