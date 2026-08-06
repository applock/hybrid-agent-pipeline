#!/usr/bin/env bash
# Start local AI stack: one MLX LM server (coding-llm) + LiteLLM proxy.
#
# Model assignments:
#   planning-llm → qwen2.5-coder:14b via Ollama (port 11434) — fast JSON output
#   coding-llm   → Devstral-Small-2507 via MLX  (port 13002) — agentic Java codegen
#   expert-llm   → Claude via hai proxy          (port 6655)  — overseer, code review
#
# Note: phi-4-reasoning (MLX port 13001) is available as an alternative planning-llm
# but exhausts tokens on internal thinking for structured JSON tasks locally.
# See config/litellm.yaml for how to switch.
#
# Port assignments:
#   11434 — Ollama (planning-llm: qwen2.5-coder:14b)
#   13002 — MLX coding-llm (Devstral-Small-2507)
#   4000  — LiteLLM proxy (all agents point here)
#
# RAM at rest: qwen2.5-coder (Ollama, ~8.5 GB) + Devstral (MLX, ~13 GB) = ~21.5 GB
# Fits alongside daily apps (~35 GB) in 48 GB M4 Pro.
#
# Re-run safe: if servers are already running they are skipped.

set -e

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
LITELLM_PORT=4000
CODING_PORT=13002
CODING_LLM_MLX="mlx-community/Devstral-Small-2507-4bit"

echo "=== Starting local AI stack ==="
echo "  planning-llm : qwen2.5-coder:14b  → Ollama :11434"
echo "  coding-llm   : $CODING_LLM_MLX   → MLX :$CODING_PORT"
echo "  expert-llm   : Claude via hai     → :6655"
echo ""

# ── Apple Silicon: coding-llm MLX server ──────────────────────────────────────
if [[ "$(uname -m)" == "arm64" ]]; then
  if ! command -v mlx_lm.server &>/dev/null; then
    echo "  mlx-lm not installed. Run: uv tool install mlx-lm"
    echo "  (uv tool install puts mlx_lm.server on PATH without a venv)"
    exit 1
  fi

  echo "[1/3] coding-llm MLX server (port $CODING_PORT)..."
  if curl -sf "http://127.0.0.1:${CODING_PORT}/v1/models" > /dev/null 2>&1; then
    echo "  already running on :${CODING_PORT} — skipping"
  else
    mlx_lm.server \
      --model "${CODING_LLM_MLX}" \
      --port "${CODING_PORT}" \
      --host 127.0.0.1 \
      > /tmp/mlx-coding.log 2>&1 &
    CODING_PID=$!
    echo "  PID ${CODING_PID} — log: /tmp/mlx-coding.log"
  fi

  # Wait for coding MLX server to be ready (auto-downloads on first run)
  echo ""
  echo "  Waiting for MLX coding server (first run downloads ~13 GB from HuggingFace)..."
  echo "  Watch progress: tail -f /tmp/mlx-coding.log"
  retries=0
  until curl -sf "http://127.0.0.1:${CODING_PORT}/v1/models" > /dev/null 2>&1; do
    retries=$((retries + 1))
    if [[ $retries -ge 900 ]]; then
      echo "  ERROR: MLX coding server did not start within 30 min"
      echo "  Check: tail -f /tmp/mlx-coding.log"
      exit 1
    fi
    if (( retries % 15 == 0 )); then
      elapsed=$(( retries * 2 ))
      echo "  Still waiting for :${CODING_PORT} (~${elapsed}s elapsed)..."
    fi
    sleep 2
  done
  echo "  ✓ MLX :${CODING_PORT} ready"

else
  echo "[1/3] Non-Apple-Silicon — Ollama serves both models (no MLX)"
  echo "  Ensure Ollama is running: OLLAMA_KEEP_ALIVE=0 ollama serve"
  echo "  Required models: ollama pull qwen2.5-coder:14b && ollama pull devstral"
  echo "  Switch litellm.yaml coding-llm to Ollama fallback (see comments in that file)."
fi

# ── LiteLLM proxy ─────────────────────────────────────────────────────────────
echo "[2/3] Checking Ollama for planning-llm (qwen2.5-coder:14b)..."
if ! curl -sf "http://localhost:11434/api/tags" > /dev/null 2>&1; then
  echo "  WARNING: Ollama not running. Start it first: OLLAMA_KEEP_ALIVE=0 ollama serve"
  echo "  Then ensure model is pulled: ollama pull qwen2.5-coder:14b"
else
  # Check if qwen2.5-coder:14b is already pulled
  if curl -sf "http://localhost:11434/api/tags" 2>/dev/null | grep -q "qwen2.5-coder:14b"; then
    echo "  ✓ qwen2.5-coder:14b already pulled"
  else
    echo "  ⚠ qwen2.5-coder:14b not found in Ollama. Pulling now (~8.5 GB)..."
    ollama pull qwen2.5-coder:14b
    echo "  ✓ qwen2.5-coder:14b ready"
  fi
fi

echo "[3/3] LiteLLM proxy (port ${LITELLM_PORT})..."

if curl -sf "http://localhost:${LITELLM_PORT}/health/liveliness" > /dev/null 2>&1; then
  echo "  already running on :${LITELLM_PORT} — skipping"
else
  if [[ -f "${REPO_DIR}/.venv/bin/activate" ]]; then
    # shellcheck source=/dev/null
    . "${REPO_DIR}/.venv/bin/activate"
  fi

  if ! command -v litellm &>/dev/null; then
    echo "  litellm not found. Set up the project venv first:"
    echo "    cd ${REPO_DIR}"
    echo "    uv venv .venv -p 3.11.14 && source .venv/bin/activate"
    echo "    uv pip install -r requirements.txt"
    exit 1
  fi

  if [[ -f "${REPO_DIR}/.env" ]]; then
    set -a && source "${REPO_DIR}/.env" && set +a
  fi

  litellm --config "${REPO_DIR}/config/litellm.yaml" --port "${LITELLM_PORT}" \
    > /tmp/litellm.log 2>&1 &
  LITELLM_PID=$!

  retries=0
  until curl -sf "http://localhost:${LITELLM_PORT}/health/liveliness" > /dev/null 2>&1; do
    retries=$((retries + 1))
    if [[ $retries -ge 30 ]]; then
      echo "  ERROR: LiteLLM did not start within 60s — check /tmp/litellm.log"
      exit 1
    fi
    sleep 2
  done
  echo "  PID ${LITELLM_PID} — log: /tmp/litellm.log"
fi

echo ""
echo "=== Local AI stack ready ==="
echo "  planning-llm : http://localhost:11434 (qwen2.5-coder:14b via Ollama)"
echo "  coding-llm   : http://localhost:${CODING_PORT}/v1 (Devstral-Small-2507 via MLX)"
echo "  LiteLLM      : http://localhost:${LITELLM_PORT}/v1 (aliases: planning-llm, coding-llm, expert-llm)"
echo ""
echo "  curl http://localhost:${LITELLM_PORT}/health"
echo "  curl http://localhost:${LITELLM_PORT}/v1/models"
