#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# run_tests.sh — Run project tests in an isolated virtual environment
#
# Optimizations:
#   - Uses `uv` for venv creation + pip install when available (10-50× faster)
#   - Falls back to standard python3 -m venv + pip if uv is not installed
#   - Timing reported for each stage
#
# Usage:
#   ./scripts/run_tests.sh                          # Run all tests
#   ./scripts/run_tests.sh -v                       # Verbose output
#   ./scripts/run_tests.sh tests/test_state.py -v   # Run specific test file
#   ./scripts/run_tests.sh -k cache                 # Run only tests matching "cache"
#   ./scripts/run_tests.sh --tb=long                # Full tracebacks
#
# All arguments are passed directly to pytest.
#
# Prerequisites:
#   - Python 3.11+ available as python3
#   - requirements.txt in project root
#   - (Optional) uv installed: `curl -LsSf https://astral.sh/uv/install.sh | sh`
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
PROJECT_ROOT="$(dirname "$SCRIPT_DIR")"
cd "$PROJECT_ROOT"

TEST_VENV=".venv-test"
PYTHON="${PYTHON:-python3}"

# Timer helper
TOTAL_START=$SECONDS

echo "═══════════════════════════════════════════════════════════════"
echo "  hybrid-agent-pipeline — Test Runner"
echo "═══════════════════════════════════════════════════════════════"
echo ""

# ── Detect uv ─────────────────────────────────────────────────────────────────
USE_UV=false
if command -v uv &>/dev/null; then
    USE_UV=true
    echo "  ⚡ Using uv ($(uv --version 2>/dev/null || echo 'unknown'))"
else
    echo "  📦 Using standard pip (install uv for 10-50× faster installs)"
fi

# ── Step 1: Create venv ───────────────────────────────────────────────────────
STEP_START=$SECONDS
echo ""
echo "▶ Step 1: Creating isolated test environment ($TEST_VENV)..."
rm -rf "$TEST_VENV"
if $USE_UV; then
    uv venv "$TEST_VENV" --python "$PYTHON" -q
else
    $PYTHON -m venv "$TEST_VENV"
fi

# Activate
source "$TEST_VENV/bin/activate"
echo "  ✓ Python: $(python --version) at $(which python)"
echo "  ⏱  $(( SECONDS - STEP_START ))s"

# ── Step 2: Install dependencies ──────────────────────────────────────────────
STEP_START=$SECONDS
echo ""
echo "▶ Step 2: Installing project dependencies..."
if $USE_UV; then
    echo "  Installing via: uv pip"
    uv pip install -r requirements.txt 2>&1
    if [ -f "requirements-dev.txt" ]; then
        uv pip install -r requirements-dev.txt 2>&1
    fi
    uv pip install pytest 2>&1
else
    echo "  Installing via: pip"
    python -m pip install --upgrade pip -q
    python -m pip install -r requirements.txt -q
    if [ -f "requirements-dev.txt" ]; then
        python -m pip install -r requirements-dev.txt -q
    fi
    python -m pip install pytest -q
fi
if $USE_UV; then
    PKG_COUNT=$(uv pip list 2>/dev/null | wc -l | tr -d ' ')
else
    PKG_COUNT=$(python -m pip list 2>/dev/null | wc -l | tr -d ' ')
fi
echo "  ✓ $PKG_COUNT packages installed"
echo "  ⏱  $(( SECONDS - STEP_START ))s"

# ── Step 3: Run tests ─────────────────────────────────────────────────────────
STEP_START=$SECONDS
echo ""
echo "▶ Step 3: Running tests..."
echo "  Test files:"
find tests/ -name "test_*.py" | sort | while read f; do echo "    • $f"; done
echo ""

# Pass all script arguments to pytest
set +e
python -m pytest "$@" --tb=short
TEST_EXIT_CODE=$?
set -e
echo "  ⏱  Tests took $(( SECONDS - STEP_START ))s"

# ── Step 4: Cleanup ───────────────────────────────────────────────────────────
STEP_START=$SECONDS
echo ""
echo "▶ Step 4: Cleaning up..."
deactivate 2>/dev/null || true
rm -rf "$TEST_VENV"
rm -rf .pytest_cache
rm -f CACHEDIR.TAG
find . -type d -name "__pycache__" -not -path "./.venv/*" -exec rm -rf {} + 2>/dev/null || true
echo "  ✓ $TEST_VENV, .pytest_cache, CACHEDIR.TAG, __pycache__ removed"
echo "  ⏱  $(( SECONDS - STEP_START ))s"

# ── Report ────────────────────────────────────────────────────────────────────
TOTAL_ELAPSED=$(( SECONDS - TOTAL_START ))
echo ""
echo "═══════════════════════════════════════════════════════════════"
if [ $TEST_EXIT_CODE -eq 0 ]; then
    echo "  ✅ ALL TESTS PASSED (total: ${TOTAL_ELAPSED}s)"
else
    echo "  ❌ TESTS FAILED (exit code: $TEST_EXIT_CODE, total: ${TOTAL_ELAPSED}s)"
fi
echo "═══════════════════════════════════════════════════════════════"

exit $TEST_EXIT_CODE