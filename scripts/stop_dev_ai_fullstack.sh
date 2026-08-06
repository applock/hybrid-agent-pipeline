#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════════
# Stop the FULL development stack:
#   1. Backend API server (uvicorn :7000)
#   2. AI models (MLX + LiteLLM via stop_ai_models.sh)
#
# Usage:
#   ./scripts/stop_dev_ai_pipeline.sh
#
# Safe to run multiple times — skips services that aren't running.
# ═══════════════════════════════════════════════════════════════════════════════

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPTS_DIR="${REPO_DIR}/scripts"
BACKEND_PORT=7000

echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║       ⛔ Agent Pipeline — Stopping Development Stack         ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""

# ── Step 1: Stop Backend API ──────────────────────────────────────────────────
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  [1/2] Stopping Backend API (:${BACKEND_PORT})..."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"

UVICORN_PIDS=$(pgrep -f "uvicorn.*main:app" 2>/dev/null || true)
if [[ -n "$UVICORN_PIDS" ]]; then
  echo "  Stopping uvicorn (PIDs: $UVICORN_PIDS)..."
  kill $UVICORN_PIDS 2>/dev/null && echo "  ✓ Backend stopped" || echo "  (already stopped)"
else
  echo "  Backend not running — skipping"
fi

echo ""

# ── Step 2: Stop AI Stack ─────────────────────────────────────────────────────
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  [2/2] Stopping AI Stack (MLX + LiteLLM)..."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

bash "${SCRIPTS_DIR}/stop_ai_models.sh"

echo ""

# ── Verify all ports are free ─────────────────────────────────────────────────
sleep 1
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  Port verification:"
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
for port in $BACKEND_PORT 4000; do
  if curl -sf "http://localhost:${port}" > /dev/null 2>&1; then
    echo "  ⚠ :${port} still responding — may need a moment to exit"
  else
    echo "  ✓ :${port} free"
  fi
done

echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║  ✅ All services stopped                                     ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""