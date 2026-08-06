# hybrid-agent-pipeline

A fully local, multi-agent coding pipeline that autonomously delivers code changes, tests, and quality validation from a Jira ticket or plain-text requirements. Runs entirely on your machine using local LLMs — no cloud dependency for code generation.

## What It Does

1. **Parses requirements** — from Jira ticket or freeform text
2. **Plans implementation** — scans your codebase, identifies affected files, creates per-repo task assignments
3. **Writes code** — parallel multi-file code generation across repositories
4. **Runs tests** — generates JUnit 5 tests and executes them
5. **Reviews quality** — independent code review with structured MUST/SHOULD/NIT feedback
6. **Commits on success** — only after all quality gates pass

Two human approval gates ensure the AI understood requirements correctly and the technical plan is sound before any code is written.

## Key Features

- **100% local inference** — LLMs run on your machine (MLX on macOS, Ollama on Windows)
- **Multi-agent architecture** — 15 specialized agents with registry-based resolution
- **Parallel execution** — multiple repos processed simultaneously via LangGraph Send API
- **Configurable topology** — add/remove agents by editing `graph.yaml` (no code changes)
- **Per-stage model selection** — switch any stage between local and cloud (Claude) at runtime
- **MCP integration** — connect external context servers (Jira, filesystem, custom) via Model Context Protocol
- **Web UI** — real-time pipeline monitoring with SSE streaming, session history, approval panels
- **Semantic LLM cache** — FAISS-based response caching eliminates redundant inference calls

## Architecture at a Glance

```
Input (Jira/Text) → Parser → [Approval] → Feasibility → Planner → [Approval]
    → Code Workers (parallel) → Checkstyle → Tests → Overseer
    → Coverage → Code Review → Apply Fixes → Final Gate → Commit
```

**Models used:**
| Role | Default Model | Purpose |
|------|--------------|---------|
| Planning | Phi-4-reasoning 14B (local) | Parsing, planning, test generation |
| Coding | Devstral-Small-2507 24B (local) | Multi-file code generation |
| Expert | Claude via hai proxy (cloud) | Quality evaluation, code review |

## Quick Start

```bash
# 1. Clone and setup
cd ~/nexusdev/hybrid-agent-pipeline
cp .env.example .env                    # configure Jira credentials
uv venv .venv && source .venv/bin/activate
uv pip install -r requirements.txt

# 2. Start AI models + server
./scripts/start_dev_ai_fullstack.sh     # starts Ollama/MLX + LiteLLM + FastAPI

# 3. Open the UI
open http://localhost:7000
```

→ Detailed setup: [`docs/HOW-TO-RUN.md`](docs/HOW-TO-RUN.md)

## Running Tests

```bash
./scripts/run_tests.sh          # isolated venv, auto-installs pytest
./scripts/run_tests.sh -v       # verbose
./scripts/run_tests.sh -k cache # filter by name
```

## Project Structure

```
├── main.py              FastAPI server (41 endpoints)
├── graph.yaml           Pipeline topology (declarative)
├── config.py            Model config, repo paths
├── src/agents/          15 agents (AbstractAgent subclasses)
├── src/tools/           7 tools (AbstractTool subclasses)
├── src/core/            Graph loader, registry, config, cache
├── pipeline/agents/     Thin shims (backward compat)
├── tools/               Thin shims (backward compat)
├── tests/               Automated test suite
├── scripts/             Startup, shutdown, test scripts
├── config/              LiteLLM + Continue.dev configs
├── docs/                Design docs, tech debt, research
└── ui/                  Vanilla JS web interface
```

## Documentation

| Document | Purpose |
|----------|---------|
| [`docs/HOW-TO-RUN.md`](docs/HOW-TO-RUN.md) | Step-by-step setup guide |
| [`docs/DESIGN-README.md`](docs/DESIGN-README.md) | Full architecture & design decisions |
| [`docs/TECH-DEBT.md`](docs/TECH-DEBT.md) | Known limitations & future work |
| [`docs/UPGRADE-GUIDE.md`](docs/UPGRADE-GUIDE.md) | Dependency upgrade instructions |

## Requirements

- Python 3.11+
- macOS (Apple Silicon) or Windows
- 48 GB RAM recommended (32 GB minimum)
- Java 21 + Maven 3.8+ (for target project builds)
- Ollama (planning-llm) + MLX LM (coding-llm, macOS only)

## License

See [LICENSE](LICENSE).