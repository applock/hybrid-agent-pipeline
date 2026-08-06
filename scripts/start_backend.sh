#!/usr/bin/env bash
# Start the pipeline FastAPI server and open the UI
set -e

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PORT=7000

echo "=== Starting Pipeline UI (port ${PORT}) ==="

cd "${REPO_DIR}"

if [[ ! -f .env ]]; then
  echo "Warning: .env not found — copying from .env.example"
  cp .env.example .env
fi

uvicorn main:app \
  --host 127.0.0.1 \
  --port "${PORT}" \
  --reload \
  > /tmp/pipeline-ui.log 2>&1 &

echo "Pipeline server started (PID $!) — log: /tmp/pipeline-ui.log"
echo ""
echo "UI: http://localhost:${PORT}/ui/index.html"
echo "API docs: http://localhost:${PORT}/docs"

# Open UI in default browser (macOS)
if [[ "$(uname)" == "Darwin" ]]; then
  sleep 1.5 && open "http://localhost:${PORT}/ui/index.html" &
fi
