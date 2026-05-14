#!/bin/zsh

set -euo pipefail

LOCALMIND_DIR="${LOCALMIND_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
PYTHON_BIN="${PYTHON_BIN:-$LOCALMIND_DIR/.venv/bin/python}"
IMPORT_SCRIPT="${IMPORT_SCRIPT:-$LOCALMIND_DIR/scripts/import_omi_memories.py}"
API_BASE_URL="${API_BASE_URL:-http://127.0.0.1:8765}"
API_TOKEN="${LOCALMIND_API_TOKEN:-}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/localmind}"
LOCK_DIR="${LOCK_DIR:-${TMPDIR:-/tmp}/localmind-omi-sync.lock}"
LOCK_PID_FILE="$LOCK_DIR/pid"

mkdir -p "$LOG_DIR"

timestamp() {
  date '+%Y-%m-%d %H:%M:%S'
}

if mkdir "$LOCK_DIR" 2>/dev/null; then
  :
elif [[ -f "$LOCK_PID_FILE" ]] && kill -0 "$(cat "$LOCK_PID_FILE" 2>/dev/null)" 2>/dev/null; then
  echo "[$(timestamp)] Omi sync skipped: another run is still active"
  exit 0
else
  echo "[$(timestamp)] Removing stale Omi sync lock"
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR"
fi
echo "$$" > "$LOCK_PID_FILE"
trap 'rm -rf "$LOCK_DIR" >/dev/null 2>&1 || true' EXIT

echo "[$(timestamp)] Starting Omi -> LocalMind sync"

if ! find "$HOME/Library/Application Support/Omi/users" -maxdepth 2 -name omi.db -print -quit >/dev/null 2>&1; then
  echo "[$(timestamp)] No local Omi database found, skipping"
  exit 0
fi

if [[ ! -x "$PYTHON_BIN" ]]; then
  echo "[$(timestamp)] Python runtime not found: $PYTHON_BIN"
  exit 1
fi

if [[ ! -f "$IMPORT_SCRIPT" ]]; then
  echo "[$(timestamp)] Import script not found: $IMPORT_SCRIPT"
  exit 1
fi

if [[ -z "$API_TOKEN" ]]; then
  echo "[$(timestamp)] LOCALMIND_API_TOKEN not configured"
  exit 1
fi

LOCALMIND_API_TOKEN="$API_TOKEN" \
  "$PYTHON_BIN" "$IMPORT_SCRIPT" \
  --api-base-url "$API_BASE_URL"

echo "[$(timestamp)] Omi -> LocalMind sync finished"
