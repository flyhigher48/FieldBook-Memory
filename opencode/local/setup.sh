#!/usr/bin/env bash
# Add FieldBook to one of your projects for OpenCode with your own model server.
#   ./setup.sh <project-dir>
# Copies the plugin, slash commands and an opencode.json that reads your model server
# from LOCAL_LLM_* variables, then writes .agent-memory/project.toml. The memory itself
# starts empty and fills as you work.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
target="${1:?usage: ./setup.sh <project-dir>}"
[ -d "$target" ] || { echo "$target is not a directory" >&2; exit 1; }
target="$(cd "$target" && pwd)"
mkdir -p "$target/.opencode/plugins" "$target/.opencode/commands"
cp "$repo/opencode/plugins/fieldbook.ts" "$target/.opencode/plugins/"
cp "$repo/opencode/commands/"*.md "$target/.opencode/commands/"
if [ -e "$target/opencode.json" ]; then
  echo "Kept your existing $target/opencode.json; merge in $here/opencode.json by hand."
else
  cp "$here/opencode.json" "$target/"
fi
fieldbook --root "$target" init
echo "Next: set LOCAL_LLM_BASE_URL and LOCAL_LLM_MODEL (see README.md), then run: $here/run.sh $target"
