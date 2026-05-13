#!/usr/bin/env bash
# Aegis — one-command startup.
# Usage:
#   ./run.sh                  # foreground, auto-opens browser
#   ./run.sh --no-browser     # don't open browser
#   ./run.sh --port 9000      # custom port
#   ./run.sh --reload         # uvicorn --reload for dev
set -e

cd "$(dirname "$0")"

PORT=8765
OPEN_BROWSER=1
RELOAD=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --no-browser) OPEN_BROWSER=0; shift ;;
    --port) PORT="$2"; shift 2 ;;
    --reload) RELOAD="--reload"; shift ;;
    -h|--help)
      grep -E '^# ' "$0" | head -10
      exit 0 ;;
    *) echo "Unknown option: $1"; exit 1 ;;
  esac
done

# Colors
G='\033[0;32m'; B='\033[0;34m'; Y='\033[1;33m'; R='\033[0;31m'; N='\033[0m'

banner() {
  echo -e "${B}╔═══════════════════════════════════════════════════════════╗${N}"
  echo -e "${B}║${N}  ${G}AEGIS${N} — Autonomous Underwriting Network                    ${B}║${N}"
  echo -e "${B}║${N}  capital risk intelligence · agents + cited evidence       ${B}║${N}"
  echo -e "${B}╚═══════════════════════════════════════════════════════════╝${N}"
}
banner

# 1. Python venv
if [[ ! -d ".venv" ]]; then
  echo -e "${Y}→${N} Creating .venv …"
  python3 -m venv .venv
fi

PYTHON=".venv/bin/python"
PIP=".venv/bin/pip"

# 2. Dependencies
if ! "$PYTHON" -c "import fastapi, llama_cloud_services" 2>/dev/null; then
  echo -e "${Y}→${N} Installing Python dependencies (one-time, ~60s)…"
  "$PIP" install --quiet --upgrade pip
  "$PIP" install --quiet -r requirements.txt
fi

# 3. .env check
if [[ ! -f ".env" ]]; then
  if [[ -f ".env.example" ]]; then
    echo -e "${R}⚠${N} No .env found. Copying .env.example → .env."
    echo -e "  ${Y}Edit .env to add your API keys before features will work fully.${N}"
    cp .env.example .env
  fi
fi

# 4. Kill any existing instance on this port
if lsof -ti :$PORT >/dev/null 2>&1; then
  echo -e "${Y}→${N} Stopping existing process on port $PORT …"
  lsof -ti :$PORT | xargs kill -9 2>/dev/null || true
  sleep 1
fi

# 5. Start uvicorn
URL="http://127.0.0.1:$PORT"
echo -e "${G}→${N} Starting server on ${G}$URL${N}"
echo

# Open browser shortly after the server boots
if [[ $OPEN_BROWSER -eq 1 ]]; then
  (
    sleep 2.5
    while ! curl -s "$URL/api/status" >/dev/null 2>&1; do sleep 0.5; done
    case "$(uname -s)" in
      Darwin) open "$URL" ;;
      Linux)  xdg-open "$URL" 2>/dev/null || true ;;
      *)      echo "Open $URL in your browser" ;;
    esac
  ) &
fi

# Run uvicorn in foreground. Ctrl+C stops everything.
exec "$PYTHON" -m uvicorn app.main:app \
  --host 0.0.0.0 \
  --port "$PORT" \
  --log-level info \
  $RELOAD
