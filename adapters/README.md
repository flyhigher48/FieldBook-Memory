# Adapters

All memory logic lives in the Python daemon (`python -m fieldbook_memory daemon`). An adapter is
the thin harness-specific layer that calls it.

| harness | file | install |
|---|---|---|
| OpenCode v2 | `opencode/plugins/fieldbook.ts` | copy to `<project>/.opencode/plugins/` or `~/.config/opencode/plugins/` |
| pi | `adapters/pi/fieldbook.ts` | copy to `~/.pi/agent/extensions/` or `<project>/.pi/extensions/` (trusted projects) |
| anything else | `adapters/generic/README.md` | speak the JSON-lines protocol, or call the CLI |

Every adapter does the same five things:

1. **inject**: before the model works on a prompt, call `context {query, budget_tokens, agent}` and
   add `text` to the end of that user message in the outgoing request; then
   `usage_injected {session_id, ids, agent, query}`. Do not put it in the system prompt, and send the
   same text with that message on every later call: a change to anything already sent breaks prompt
   caches and session ids derived from a hash of the conversation;
2. **tool notes**: before or after engineering tool calls, `context {query, focus_paths}` for the files touched,
   and `match_error {log_text}` on solver errors;
3. **usage**: IDs the agent cites (assistant text, tool input such as `memory_get D-0002`) go to
   `usage_used {session_id, text | input}`;
4. **capture**: user and assistant messages go to `observe_append {session_id, root_id, messages, trigger}`
   at checkpoints (idle, compaction, fix detected, shutdown);
5. **fail open**: memory errors never break the agent.

Both adapters set `FIELDBOOK_PYTHON` to the Python that has `fieldbook_memory` installed. On Windows this is
the full path to `python.exe`.

The pi adapter follows pi's documented extension API (`docs/extensions.md`). It has been
type-checked against pi 1.4.0 and run inside it with a mock model server. It keeps the attached
memory as custom entries in pi's session file, which pi does not send to the model or show in the
chat. `fieldbook forget` does not reach these copies: delete the session as well.
