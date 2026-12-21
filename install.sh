#!/usr/bin/env bash
# Install the durable-todos skill for Devin CLI.
# Copies the skill into ~/.config/devin/skills/ and prints the hooks
# configuration (with absolute paths resolved) to merge into config.json.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.config/devin/skills/durable-todos"

mkdir -p "$HOME/.config/devin/skills"
rm -rf "$DEST"
cp -R "$SRC/durable-todos" "$DEST"
chmod +x "$DEST"/scripts/*.py 2>/dev/null || true

echo "Installed skill to: $DEST"
echo
echo "Next step: merge the following into the \"hooks\" object of"
echo "~/.config/devin/config.json (append to existing arrays, do not overwrite),"
echo "then restart Devin CLI:"
echo
sed "s|\$HOME|$HOME|g" "$SRC/hooks.example.json"
