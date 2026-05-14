#!/bin/bash
set -euo pipefail

LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"

SERVICES=(
  "com.localmind.server"
  "com.localmind.mcp"
  "com.localmind.watcher"
  "com.localmind.telegram"
)

for label in "${SERVICES[@]}"; do
  launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1 || true
  rm -f "$LAUNCH_AGENTS_DIR/$label.plist"
  echo "Removed $label"
done
