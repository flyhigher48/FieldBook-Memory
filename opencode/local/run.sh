#!/usr/bin/env bash
# Start OpenCode in your project with your own OpenAI-compatible model server.
#   ./run.sh <project-dir> [opencode args...]
# Reads LOCAL_LLM_BASE_URL, LOCAL_LLM_MODEL and (optional) LOCAL_LLM_API_KEY from the environment,
# or from ~/.config/fieldbook/llm.env if that file exists (override with FIELDBOOK_LLM_ENV).
set -euo pipefail
project="${1:?usage: ./run.sh <project-dir> [opencode args...]}"; shift
envfile="${FIELDBOOK_LLM_ENV:-$HOME/.config/fieldbook/llm.env}"
[ -f "$envfile" ] && . "$envfile"
: "${LOCAL_LLM_BASE_URL:?set LOCAL_LLM_BASE_URL, e.g. http://127.0.0.1:8080/v1}"
: "${LOCAL_LLM_MODEL:?set LOCAL_LLM_MODEL to the model name your server expects}"
export LOCAL_LLM_BASE_URL LOCAL_LLM_MODEL LOCAL_LLM_API_KEY="${LOCAL_LLM_API_KEY:-none}"
# privacy and offline use
export OPENCODE_DISABLE_CLAUDE_CODE=1 OPENCODE_DISABLE_AUTOUPDATE=1 OPENCODE_DISABLE_MODELS_FETCH=1
export DO_NOT_TRACK=1 DISABLE_TELEMETRY=1
# FieldBook: the plugin's daemon and the observer use the same server
export FIELDBOOK_PYTHON="${FIELDBOOK_PYTHON:-python3}"
export MEMORY_LLM_BASE_URL="$LOCAL_LLM_BASE_URL" MEMORY_LLM_MODEL="$LOCAL_LLM_MODEL" MEMORY_LLM_API_KEY="$LOCAL_LLM_API_KEY"
cd "$project"
exec opencode "$@"
