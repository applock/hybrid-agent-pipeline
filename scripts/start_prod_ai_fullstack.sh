#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════════════════════════
# Start the PRODUCTION stack in one command:
#   1. AI models (Ollama + MLX + LiteLLM proxy on :4000)
#   2. Backend API server (FastAPI on :7000 — production mode, no reload)
#
# UI is served directly by FastAPI at http://localhost:7000/ui/index.html
#
# Usage:
#   ./scripts/start_ai_pipeline.sh
#
# To stop everything:
#   ./scripts/stop_prod_ai_fullstack.sh
# ═══════════════════════════════════════════════════════════════════════════════
set -e

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SCRIPTS_DIR="${REPO_DIR}/scripts"
BACKEND_PORT=7000
WORKERS=2

echo ""
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║       ⚡ Hybrid Agent Pipeline — Production Stack            ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""

# ── Step 1: Start AI models (LiteLLM + Ollama + MLX) ─────────────────────────
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  [1/2] Starting AI stack (LiteLLM :4000 + AI models)..."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

bash "${SCRIPTS_DIR}/start_ai_models.sh"

echo ""

# ── Step 2: Start Backend API (Production) ────────────────────────────────────
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo "  [2/2] Starting Backend API (FastAPI :${BACKEND_PORT} — production)..."
echo "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"
echo ""

cd "${REPO_DIR}"

if [[ ! -f .env ]]; then
  echo "  Warning: .env not found — copying from .env.example"
  cp .env.example .env
fi

# ── Venv management ──────────────────────────────────────────────────────────
if [[ ! -f "${REPO_DIR}/.venv/bin/activate" ]]; then
  echo "  ⚠ No venv found at .venv/ — creating one..."
  if ! command -v uv &>/dev/null; then
    echo "  ❌ ERROR: 'uv' not found. Install it first: brew install uv"
    exit 1
  fi
  uv venv "${REPO_DIR}/.venv"
  source "${REPO_DIR}/.venv/bin/activate"
  uv pip install -r "${REPO_DIR}/requirements.txt"
  echo "  ✓ Fresh venv ready"
else
  source "${REPO_DIR}/.venv/bin/activate"
  echo "  ✓ Python venv activated"
fi

if curl -sf "http://localhost:${BACKEND_PORT}/docs" > /dev/null 2>&1; then
  echo "  ✓ Backend already running on :${BACKEND_PORT} — skipping"
else
  uvicorn main:app \
    --host 127.0.0.1 \
    --port "${BACKEND_PORT}" \
    --workers "${WORKERS}" \
    > /tmp/pipeline-backend.log 2>&1 &
  BACKEND_PID=$!
  echo "  Backend started (PID ${BACKEND_PID}, ${WORKERS} workers) — log: /tmp/pipeline-backend.log"

  # Wait for backend to be ready
  retries=0
  until curl -sf "http://localhost:${BACKEND_PORT}/docs" > /dev/null 2>&1; do
    retries=$((retries + 1))
    if [[ $retries -ge 30 ]]; then
      echo ""
      echo "  ❌ ERROR: Backend did not start within 60s"
      echo ""
      echo "  Last 15 lines of /tmp/pipeline-backend.log:"
      echo "  ─────────────────────────────────────────────"
      tail -15 /tmp/pipeline-backend.log 2>/dev/null | sed 's/^/  /'
      echo "  ─────────────────────────────────────────────"
      exit 1
    fi
    sleep 2
  done
  echo "  ✓ Backend ready on :${BACKEND_PORT} (production mode)"
fi

echo ""

# ── Summary ───────────────────────────────────────────────────────────────────
echo "╔══════════════════════════════════════════════════════════════╗"
echo "║  ✅ Production Stack Ready                                   ║"
echo "╠══════════════════════════════════════════════════════════════╣"
echo "║                                                              ║"
echo "║  🧠 AI Models  : http://localhost:4000     (LiteLLM proxy)   ║"
echo "║  🔧 Backend    : http://localhost:${BACKEND_PORT}     (FastAPI + UI)    ║"
echo "║                                                              ║"
echo "║  ➡  Open UI:  http://localhost:${BACKEND_PORT}/                         ║"
echo "║  ➡  API Docs: http://localhost:${BACKEND_PORT}/docs                     ║"
echo "║                                                              ║"
echo "║  Mode: Production (${WORKERS} workers, no reload)                     ║"
echo "║                                                              ║"
echo "║  Logs:                                                       ║"
echo "║    tail -f /tmp/pipeline-backend.log                         ║"
echo "║    tail -f /tmp/litellm.log                                  ║"
echo "║                                                              ║"
echo "║  Stop: ./scripts/stop_prod_ai_fullstack.sh                   ║"
echo "╚══════════════════════════════════════════════════════════════╝"
echo ""