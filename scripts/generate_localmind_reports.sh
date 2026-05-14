#!/bin/zsh

set -euo pipefail

LOCALMIND_DIR="${LOCALMIND_DIR:-$(cd "$(dirname "$0")/.." && pwd)}"
PYTHON_BIN="${PYTHON_BIN:-$LOCALMIND_DIR/.venv/bin/python}"
REPORT_SCRIPT="${REPORT_SCRIPT:-$LOCALMIND_DIR/scripts/generate_localmind_reports.py}"
API_BASE_URL="${API_BASE_URL:-http://127.0.0.1:8765}"
OUTPUT_DIR="${OUTPUT_DIR:-$HOME/LocalMindGenerated}"
LOG_DIR="${LOG_DIR:-$HOME/Library/Logs/localmind}"
LOCK_DIR="${LOCK_DIR:-${TMPDIR:-/tmp}/localmind-reports.lock}"
LOCK_PID_FILE="$LOCK_DIR/pid"

mkdir -p "$LOG_DIR"

timestamp() {
  date '+%Y-%m-%d %H:%M:%S'
}

read_env_value() {
  local key="$1"
  /usr/bin/python3 - "$LOCALMIND_DIR/.env" "$key" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
key = sys.argv[2]
if not path.exists():
    raise SystemExit(0)
for line in path.read_text().splitlines():
    if not line or line.lstrip().startswith("#") or "=" not in line:
        continue
    name, value = line.split("=", 1)
    if name.strip() == key:
        print(value.strip().strip('"').strip("'"))
        break
PY
}

if mkdir "$LOCK_DIR" 2>/dev/null; then
  :
elif [[ -f "$LOCK_PID_FILE" ]] && kill -0 "$(cat "$LOCK_PID_FILE" 2>/dev/null)" 2>/dev/null; then
  echo "[$(timestamp)] LocalMind reports skipped: another run is still active"
  exit 0
else
  echo "[$(timestamp)] Removing stale LocalMind reports lock"
  rm -rf "$LOCK_DIR"
  mkdir "$LOCK_DIR"
fi
echo "$$" > "$LOCK_PID_FILE"
trap 'rm -rf "$LOCK_DIR" >/dev/null 2>&1 || true' EXIT

echo "[$(timestamp)] Starting LocalMind report generation"

if [[ ! -x "$PYTHON_BIN" ]]; then
  PYTHON_BIN="/usr/bin/python3"
fi

if [[ ! -f "$REPORT_SCRIPT" ]]; then
  echo "[$(timestamp)] Report script not found: $REPORT_SCRIPT"
  exit 1
fi

API_TOKEN="${LOCALMIND_API_TOKEN:-}"
if [[ -z "$API_TOKEN" || ${#API_TOKEN} -lt 40 ]]; then
  API_TOKEN="$(read_env_value LOCALMIND_API_TOKEN)"
fi
if [[ -z "$API_TOKEN" ]]; then
  echo "[$(timestamp)] LocalMind API token not configured"
  exit 1
fi

LOCALMIND_API_TOKEN="$API_TOKEN" \
  "$PYTHON_BIN" "$REPORT_SCRIPT" \
  --api-base-url "$API_BASE_URL" \
  --output-dir "$OUTPUT_DIR"

echo "[$(timestamp)] LocalMind report generation finished"
