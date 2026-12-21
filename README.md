# devin-todo-management-skill

A [Devin CLI](https://devin.ai) skill + lifecycle hooks that give `todo_write` task lists **durable, file-backed storage** — surviving context compaction, resumable across sessions, and queryable as data instead of prose.

## The problem

`todo_write` keeps task state inside the agent's context window. After context compaction or a session resume, the list can be lost or drift out of sync. This skill mirrors every `todo_write` call to disk automatically and adds structure for parallel work:

- **`.jsonl` event log** — one timestamped JSON event per `todo_write` call. Supports status filters, `done_at` reconstruction, and plain `grep`/`jq` access.
- **`.plan.json`** — task ids, parallel **tracks**, and `depends_on` wait-for relations. Every write is validated (unique ids, existing dependency targets, acyclicity) before an atomic save, so a broken graph cannot be persisted.
- **Query CLI** — merged track view, `--blocked` (tasks that cannot start yet), `--graph` (dependency edges, critical path, bottlenecks), `--track`, `--status`, `--history`, `--contains`.
- **Hook re-injection** — `SessionStart` / `PostCompaction` hooks put the latest task state (plus a blocked-task summary when a plan exists) back into context automatically.

## Repository layout

```
durable-todos/
├── SKILL.md            # agent-facing skill doc: rules, formats, commands
└── scripts/
    ├── todo_sync.py    # hook entrypoint: mirrors todo_write → .jsonl, re-injects state
    ├── todo_query.py   # query CLI: merged view / blocked / graph / filters
    └── taskctl.py      # validated .plan.json writer: add / update / rm / show / check
hooks.example.json      # "hooks" fragment to merge into ~/.config/devin/config.json
install.sh              # copies the skill into ~/.config/devin/skills/ and prints ready-to-paste hook config
```

## Requirements

- Devin CLI with lifecycle hooks support
- Python 3 — **standard library only**, no pip installs

## Install

```bash
git clone https://github.com/harusan-renzyu/devin-todo-management-skill.git
cd devin-todo-management-skill
./install.sh
```

`install.sh` copies the skill to `~/.config/devin/skills/durable-todos/` and prints the hook configuration with absolute paths already resolved. Merge that JSON into the `"hooks"` object of `~/.config/devin/config.json` (merge the arrays — do not overwrite existing hooks), then restart Devin CLI.

## Usage

Once installed, the agent uses the skill automatically: every `todo_write` is mirrored to disk, plans are written through `taskctl.py`, and state is re-injected after compaction. See [`durable-todos/SKILL.md`](durable-todos/SKILL.md) for the full format reference.

> **Mid-session install:** lifecycle hooks bind at session start, so a session that was already running when the hooks were added will not auto-mirror. In that case the agent falls back to manual mode — `todo_sync.py record` appends the same event by hand (deduplicated, safe alongside live hooks). See the "Manual mode" section of SKILL.md.

Manual inspection:

```bash
# merged view with tracks, waits/blocks, done_at timestamps
python3 ~/.config/devin/skills/durable-todos/scripts/todo_query.py <session-id>

# dependency graph: edges, critical path, bottlenecks, currently blocked
python3 ~/.config/devin/skills/durable-todos/scripts/todo_query.py <session-id> --graph

# raw event log (append-only JSONL)
tail -1 ~/.config/devin/todos/<session-id>.jsonl | jq '.todos'
```

## Data files

Written under `~/.config/devin/todos/` (override the directory with the `DURABLE_TODOS_DIR` environment variable):

| File | Contents |
|---|---|
| `<session>.jsonl` | Append-only event log — one JSON object per `todo_write` call |
| `<session>.plan.json` | Validated task graph: ids, tracks, `depends_on` |

The `.jsonl` log is the source of truth for **status**; `.plan.json` is the source of truth for **structure**. Both live outside the context window, so they survive compaction.

## License

[MIT](LICENSE)
