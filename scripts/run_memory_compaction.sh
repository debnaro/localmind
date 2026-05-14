#!/bin/zsh

set -euo pipefail

LOCALMIND_DIR="${LOCALMIND_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
PYTHON_BIN="${PYTHON_BIN:-$LOCALMIND_DIR/.venv/bin/python}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/localmind}"
LOCK_DIR="${LOCK_DIR:-${TMPDIR:-/tmp}/localmind-compaction.lock}"
LOCK_PID_FILE="$LOCK_DIR/pid"

mkdir -p "$LOG_DIR"

timestamp() {
  date '+%Y-%m-%d %H:%M:%S'
}

if mkdir "$LOCK_DIR" 2>/dev/null; then
  :
elif [[ -f "$LOCK_PID_FILE" ]] && kill -0 "$(cat "$LOCK_PID_FILE" 2>/dev/null)" 2>/dev/null; then
  echo "[$(timestamp)] LocalMind compaction skipped: another run is still active"
  exit 0
else
  echo "[$(timestamp)] Removing stale LocalMind compaction lock"
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR"
fi
echo "$$" > "$LOCK_PID_FILE"
trap 'rm -rf "$LOCK_DIR" >/dev/null 2>&1 || true' EXIT

echo "[$(timestamp)] Starting LocalMind memory compaction"

cd "$LOCALMIND_DIR"
"$PYTHON_BIN" "$LOCALMIND_DIR/scripts/run_memory_compaction.py" --defaults

echo "[$(timestamp)] LocalMind memory compaction finished"
