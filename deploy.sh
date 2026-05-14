#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOCALMIND_DIR="$SCRIPT_DIR"
LAUNCHD_TEMPLATE_DIR="$LOCALMIND_DIR/launchd"
LAUNCH_AGENTS_DIR="$HOME/Library/LaunchAgents"
LOG_DIR="$HOME/Library/Logs/localmind"
PYTHON312_BIN="/opt/homebrew/bin/python3.12"
VENV_DIR="$LOCALMIND_DIR/.venv"
VENV_PYTHON="$VENV_DIR/bin/python"
VENV_PIP="$VENV_DIR/bin/pip"

SERVICES=(
  "com.localmind.server"
  "com.localmind.mcp"
  "com.localmind.watcher"
  "com.localmind.telegram"
)

copy_env_if_missing() {
  if [[ ! -f "$LOCALMIND_DIR/.env" ]]; then
    cp "$LOCALMIND_DIR/.env.example" "$LOCALMIND_DIR/.env"
    echo "Created $LOCALMIND_DIR/.env from .env.example"
    echo "Fill in the required values, then rerun ./deploy.sh"
    exit 1
  fi
}

ensure_python312() {
  if [[ ! -x "$PYTHON312_BIN" ]]; then
    echo "Missing $PYTHON312_BIN"
    echo "Install it first with: brew install python@3.12"
    exit 1
  fi
}

ensure_venv() {
  if [[ ! -x "$VENV_PYTHON" ]]; then
    echo "Creating virtual environment with $PYTHON312_BIN..."
    "$PYTHON312_BIN" -m venv "$VENV_DIR"
  fi
}

install_dependencies() {
  echo "Installing Python dependencies into $VENV_DIR..."
  "$VENV_PIP" install --upgrade pip
  "$VENV_PIP" install -r "$LOCALMIND_DIR/requirements.txt"
}

render_plist() {
  local template_path="$1"
  local target_path="$2"
  sed \
    -e "s|__LOCALMIND_DIR__|$LOCALMIND_DIR|g" \
    -e "s|__HOME_DIR__|$HOME|g" \
    "$template_path" > "$target_path"
}

install_launch_agents() {
  mkdir -p "$LAUNCH_AGENTS_DIR" "$LOG_DIR"

  render_plist "$LAUNCHD_TEMPLATE_DIR/com.localmind.server.plist" "$LAUNCH_AGENTS_DIR/com.localmind.server.plist"
  render_plist "$LAUNCHD_TEMPLATE_DIR/com.localmind.mcp.plist" "$LAUNCH_AGENTS_DIR/com.localmind.mcp.plist"
  render_plist "$LAUNCHD_TEMPLATE_DIR/com.localmind.watcher.plist" "$LAUNCH_AGENTS_DIR/com.localmind.watcher.plist"
  render_plist "$LAUNCHD_TEMPLATE_DIR/com.localmind.telegram.plist" "$LAUNCH_AGENTS_DIR/com.localmind.telegram.plist"
}

bootstrap_service() {
  local label="$1"
  local plist_path="$LAUNCH_AGENTS_DIR/$label.plist"

  launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$plist_path"
  launchctl enable "gui/$(id -u)/$label"
  launchctl kickstart -k "gui/$(id -u)/$label"
}

print_status() {
  echo
  echo "LaunchAgent status:"
  for label in "${SERVICES[@]}"; do
    echo "----- $label -----"
    launchctl print "gui/$(id -u)/$label" | sed -n '1,20p' || true
    echo
  done
}

main() {
  copy_env_if_missing
  ensure_python312
  ensure_venv
  install_dependencies
  install_launch_agents

  for label in "${SERVICES[@]}"; do
    bootstrap_service "$label"
  done

  print_status
}

main "$@"
