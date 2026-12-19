# Generic adapter: the daemon protocol (v2)

Start `python -m fieldbook_memory daemon` in the project root. Talk to it over stdin/stdout, one JSON
object per line, UTF-8. No ports are opened, and logs go to stderr.

    → {"id": 1, "method": "context", "params": {"query": "why C3D10M?", "budget_tokens": 1500, "agent": "plan"}}
    ← {"id": 1, "result": {"text": "<project_memory>…</project_memory>", "ids": ["D-0002", …], "reason": "ok · intent why", "tokens": 212, "ms": 0.9}}

Errors come back as `{"id": …, "error": "…"}`. Answers can arrive out of order (`extract` runs in a
worker thread), so match them by `id`. Closing stdin ends the daemon: it flushes usage counts and
gives queued observer work a short grace period (`FIELDBOOK_SHUTDOWN_GRACE_S`, default 20 s).

| method | params | result |
|---|---|---|
| `ping` | – | `{ok, version, root, proto: 2}` |
| `config` | – | `{budget_tokens, tool_pattern, constants, observer, idle_debounce_s}` |
| `context` | `query, budget_tokens?, focus_paths?, agent?` | `{text, ids, reason, tokens, ms}`. `agent` selects a pack profile (`[agent_profiles]`) |
| `match_error` | `log_text, path?` | `{text, …}`: lessons whose signatures match |
| `check` | – | AGENTS.md / lint / stale report |
| `extract` | `text, save?, source?` | `{text}`: document → proposals (slow; needs an observer model) |
| `observe_append` | `session_id, messages: [{mid, role, text, tools?}], trigger?, root_id?` | `{appended, …}` |
| `observe_status` | – | inbox depth, worker state, metrics |
| `usage_injected` | `session_id, ids, agent?, query?` | `{counted}` |
| `usage_used` | `session_id, text? , input?, ids?` | `{used: [...]}`: only IDs injected in this session's current turn count |

`trigger` is one of `idle`, `compaction`, `fix_detected`, `shutdown` or `manual`. A checkpoint trigger queues the
session for the background observer.

## Without a long-running process

Shell-based harnesses (git hooks, CI, simple agents) can use the CLI instead:

    fieldbook context "why do we use C3D10M?" --agent plan
    fieldbook ask "what was the bracket mesh before revision C?" --as-of 2026-03-01
    fieldbook match-error solver.msg

Minimal Python client:

```python
import json, subprocess
p = subprocess.Popen(["python", "-m", "fieldbook_memory", "daemon"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                     text=True, encoding="utf-8")
p.stdin.write(json.dumps({"id": 1, "method": "context", "params": {"query": "bracket fillet"}}) + "\n")
p.stdin.flush()
print(json.loads(p.stdout.readline())["result"]["text"])
p.stdin.close()
```
