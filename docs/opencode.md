# Using FieldBook with OpenCode

## Setup (OpenCode v2)

1. **MCP server.** Merge `opencode/opencode.json` into your project's `opencode.json` (or your global config). Set `MEMORY_LLM_BASE_URL` (include `/v1`), `MEMORY_LLM_MODEL` and the key (`{env:…}` substitution works). Use the full path to `python.exe` in `command` if several Pythons are installed.
2. **Plugin.** Copy `opencode/plugins/fieldbook.ts` to `.opencode/plugins/` (or `~/.config/opencode/plugins/` for every project). It uses the v2 `@opencode/plugin` API through a type-only import, so there is nothing to install. Set these in the environment OpenCode starts with:

   | Variable | Default | |
   |---|---|---|
   | `FIELDBOOK_PYTHON` | `python` | **Set it to the full path of `python.exe` on Windows**, especially when OpenCode starts from a shortcut, which doesn't load your shell's PATH. |
   | `FIELDBOOK_BUDGET_TOKENS` | `project.toml` → 1500 | Pack budget |
   | `FIELDBOOK_TOOL_PATTERN` | `project.toml` → `abaqus\|solidworks\|mesh\|surrogate` | Regex, matched against the tool name (MCP tools are `<server>_<tool>`) and the tool input (so `bash` running `abaqus job=…` counts) |
   | `FIELDBOOK_OBSERVE` | on | `0`: don't send messages to the background observer (`[observer] enabled = false` in project.toml does the same per project) |
   | `FIELDBOOK_IDLE_DEBOUNCE_MS` | `project.toml` → 20000 | Wait after a session goes idle before the observer runs |
   | `FIELDBOOK_DEBUG` | off | `1`: print daemon stderr and hook errors |

   Set them per user, without admin: `setx FIELDBOOK_PYTHON "C:\Users\you\AppData\Local\Programs\Python\Python312\python.exe"`. Then restart OpenCode.
3. **Commands.** Copy `opencode/commands/*.md` to `.opencode/commands/`:
   - `/remember`: review the session and create proposals (quotes verified against the session log); accept them in `/review-memory`.
   - `/lesson [hint or log path]`: record a solver/CAD lesson from the last error and its fix.
   - `/review-memory`: go through proposals (conflicts first, with their quotes): accept, reject with a reason, or edit; also legacy proposed entries, links and duplicate entities.
   - `/observer [status|pause|resume]`: observer state, acceptance rate, drops by check; pause capture.
   - `/stale`: walk through entries whose evidence changed; re-verify or supersede them.
   - `/sync-agents [full]`: check AGENTS.md, show the diff, and write after you confirm.
   - `/ask-memory <question>`: a cited answer from reviewed memory (`memory_ask`), with gaps.
   - `/promote <ids>`: propose entries to a shared team vault (branch + merge request).
   - `/memory-savings [days]`: context saved by memory packs and which notes are used.
   - `/facts [status|on|off]`: fact extraction from sessions: see whether it is on, or switch it.
   - `/import-memory <source>`: preview, then propose entries from CLAUDE.md, AGENTS.md, Cursor rules or Claude Code memory.
4. **AGENTS.md.** Run `/sync-agents full` once. The managed block contains the constants, workflow rules, practices, assumptions, active lessons and decisions.

How the plugin behaves:

- **Where memory goes:** the pack is added to the end of your message, only in the request sent to the model. The chat shows what you typed, and the system prompt is not changed.
- **Stable requests:** each message gets its pack once. Later calls send the same text again, so provider prompt caches stay valid, and so do session ids that a gateway derives from a hash of the conversation. An edit to a memory entry therefore shows up from your next prompt.
  - The attached text is kept in OpenCode's plugin storage, so it survives a restart. It is removed when you delete the session while OpenCode has the project open; deleting it with `opencode session delete` while the project is closed leaves the copy in OpenCode's database. `fieldbook forget` does not reach these copies: delete the session as well.
  - Earlier packs stay in the conversation and use context until compaction. A pack identical to one already there is not repeated.
- **Tool notes:** relevant tool calls add up to 3 notes to their tool result, in the same way.
- **`!nomem`:** start a prompt with `!nomem` to add no new memory for that turn. Memory attached to earlier messages stays. The switch is removed before the model sees the prompt.
- **Fails open:** any daemon problem (missing Python, timeout, crash) results in no injection; the turn is never blocked. A daemon that fails to start is retried after 30 s.
- **Observer capture:** the plugin keeps the latest message window per session from the context hook and sends only new messages, in chunks of 20.
  - It sends at the `experimental.idle` hook (debounced; older hosts fall back to the `session.execution.succeeded` event), at compaction, at the next model call after a fixed solver error, and at shutdown.
  - On shutdown, the daemon gets up to 20 s (`FIELDBOOK_SHUTDOWN_GRACE_S`) to finish queued work. Anything left over is caught up on the next start.

## Using your own model server

[opencode/local](../opencode/local/README.md) is a working setup for any OpenAI-compatible endpoint: a local llama.cpp, vLLM or Ollama server, or a hosted one. OpenCode bundles the `@ai-sdk/openai-compatible` provider, so this works offline. The address, model and key come from `LOCAL_LLM_BASE_URL`, `LOCAL_LLM_MODEL` and `LOCAL_LLM_API_KEY`, and the same server drives the observer through `MEMORY_LLM_*`.

- **Set `small_model` too.** Without it, OpenCode 2.6 writes session titles with a model of its own choosing.
- **Offline:** set `OPENCODE_DISABLE_MODELS_FETCH=1` so OpenCode does not try to download its model list.

**What goes to the model server.** On a test project, we captured every request OpenCode 2.6.4 made through a local proxy. Each request held:
- the prompt;
- OpenCode's system prompt, with the date, the platform and the working-directory path;
- AGENTS.md and the FieldBook pack;
- the tool list.

The headers held a project hash and a random session id. No user name, host name or git identity was sent, but **the working-directory path is**. So run tests from a directory whose path does not identify you.

Two more sources can add your own files to every prompt:
- **Claude Code files:** set `OPENCODE_DISABLE_CLAUDE_CODE=1` so OpenCode does not read `~/.claude/CLAUDE.md` and Claude Code skills.
- **Global practices:** set `MEMORY_GLOBAL_DIR=""` so FieldBook leaves your global practices out.

**Agent profiles.** OpenCode's default agent is `build`, and the engineering and software packs give `build` only practices, lessons and constants. A question that asks *why* or about *history* still gets the decisions and assumptions it needs, whatever the profile. To change what each agent sees, edit `[agent_profiles]` in `project.toml`.

## Manual check (there is no automated OpenCode test)

1. Ask about the bracket: the reply should cite D-/A-/V- ids. With `FIELDBOOK_DEBUG=1`, the log shows the daemon starting.
2. In a new session, send the prompt with `!nomem`: no ids should appear.
3. Run a job that fails with `***ERROR: TOO MANY ATTEMPTS…`: the next model call should mention the matching lesson.
4. A prompt like "write a haiku" should get only the constants line.
5. Agree on something ("yes, use C3D10M in the fillet"), wait 20 s after the reply: `.agent-memory/.inbox/` gets the session, the journal for today appears, and with an observer model configured `/review-memory` lists a proposal quoting you.
6. Send several prompts through a logging proxy, restarting OpenCode in between: the system prompt and all earlier messages should be identical in every request, and no `<project_memory>` block should show in the chat.
