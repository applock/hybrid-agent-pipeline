#!/usr/bin/env bash
# Stop all local AI stack processes started by start_local_ai.sh.
# Safe to run multiple times — prints a message if nothing is running.

LITELLM_PORT=4000
PLANNING_PORT=13001
CODING_PORT=13002

echo "=== Stopping local AI stack ==="

# ── MLX LM servers ────────────────────────────────────────────────────────────
MLX_PIDS=$(pgrep -f "mlx_lm.server" 2>/dev/null || true)
if [[ -n "$MLX_PIDS" ]]; then
  echo "  Stopping MLX LM servers (PIDs: $MLX_PIDS)..."
  pkill -f "mlx_lm.server" && echo "  ✓ MLX servers stopped" || echo "  (already stopped)"
else
  echo "  MLX servers not running — skipping"
fi

# ── LiteLLM proxy ─────────────────────────────────────────────────────────────
LITELLM_PIDS=$(pgrep -f "litellm" 2>/dev/null || true)
if [[ -n "$LITELLM_PIDS" ]]; then
  echo "  Stopping LiteLLM proxy (PIDs: $LITELLM_PIDS)..."
  pkill -f "litellm" && echo "  ✓ LiteLLM stopped" || echo "  (already stopped)"
else
  echo "  LiteLLM not running — skipping"
fi

# ── Verify ports are free ─────────────────────────────────────────────────────
sleep 1
echo ""
for port in $PLANNING_PORT $CODING_PORT $LITELLM_PORT; do
  if curl -sf "http://localhost:${port}/health" > /dev/null 2>&1 || \
     curl -sf "http://localhost:${port}/v1/models" > /dev/null 2>&1; then
    echo "  ⚠ Port :${port} still responding — process may need a moment to exit"
  else
    echo "  ✓ :${port} free"
  fi
done

echo ""
echo "=== Stack stopped ==="
