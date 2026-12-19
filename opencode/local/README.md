# OpenCode + FieldBook with your own model server

This setup runs OpenCode and FieldBook against any OpenAI-compatible chat endpoint. It works offline with a local server (llama.cpp `llama-server`, vLLM, Ollama, LM Studio and others), and with a hosted endpoint if you prefer. Nothing in it is tied to a provider: the address, model and key all come from your environment.

## 1. Install

```bash
pip install ".[onnx]"                # from a clone of this repository
npm install -g @opencode/cli         # OpenCode v2
```

**Air-gapped machines:** install both from a local mirror or wheel/npm cache. The local embedding model needs a one-off download (`fieldbook models pull embed`). On an offline machine, copy `~/.cache/fieldbook/models/` from a connected one, or point `FIELDBOOK_MODEL_DIR` at a shared copy. Without it, FieldBook falls back to keyword search.

## 2. Point it at your model server

Set these in your shell, or in `~/.config/fieldbook/llm.env`, which `run.sh` reads:

```bash
export LOCAL_LLM_BASE_URL=http://127.0.0.1:8080/v1   # your server, including /v1
export LOCAL_LLM_MODEL=your-model-name               # the name your server expects
# export LOCAL_LLM_API_KEY=...                       # only if your server needs one
```

OpenCode uses this server for the chat. FieldBook's observer uses the same server, for proposals and facts.

## 3. Add FieldBook to your project and start OpenCode

```bash
opencode/local/setup.sh /path/to/your/project   # plugin, slash commands, opencode.json, project.toml
opencode/local/run.sh /path/to/your/project     # starts OpenCode there
```

`setup.sh` keeps an existing `opencode.json`; merge the `provider` and `mcp` blocks from [opencode.json](opencode.json) into it by hand. The memory starts empty and fills as you work: record a decision, or let the observer propose entries, then review them with `/review-memory`.

## What `run.sh` turns off

| Setting | Effect |
|---|---|
| `OPENCODE_DISABLE_CLAUDE_CODE=1` | OpenCode does not read `~/.claude/CLAUDE.md` or Claude Code skills into prompts |
| `OPENCODE_DISABLE_MODELS_FETCH=1` | no download of OpenCode's online model list (needed offline) |
| `OPENCODE_DISABLE_AUTOUPDATE=1`, `"autoupdate": false` | no update checks |
| `"share": "disabled"` | sessions are never shared |
| `DO_NOT_TRACK=1`, `DISABLE_TELEMETRY=1` | the general opt-outs OpenCode honours |

`small_model` is set to the same model, so session titles don't go to some other model.

Each request still carries OpenCode's system prompt, which includes the **working-directory path**. Work from a path that does not identify you if the server is not your own.

## Facts: on or off

With a model configured, the observer also saves short dated **facts** from your sessions, each with a quote. They rank below reviewed entries and never go into AGENTS.md. To check or switch:

```bash
fieldbook facts            # status
fieldbook facts off        # stop extracting (sets [observer] facts = false)
fieldbook facts on
```

In OpenCode, use `/facts`, `/facts off` or `/facts on`. `FIELDBOOK_FACTS=0` turns facts off for one run.
