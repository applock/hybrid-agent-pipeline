# HOW TO RUN — Agent Pipeline

This guide walks you through setting up and running the agent pipeline from scratch.
No prior DevOps or AI experience needed — follow each step in order.

---

## What This Does

You give the pipeline a **Jira ticket ID** or paste **plain text requirements**. The pipeline
automatically:
1. Parses what needs to be built and asks for your approval
2. Scans your local code to check feasibility
3. Writes code changes across all affected repositories in parallel
4. Runs checkstyle (style rules) after every code-writing step
5. Runs unit tests
6. Evaluates quality with Claude and loops back to fix problems
7. Checks test coverage (must be ≥ 80%)
8. Gets an independent code review from Claude Code
9. Applies the review comments
10. Runs a final build — commits everything and updates Jira on success

---

## Part A — Prerequisites

You need to install these tools once. Check what you already have:

```bash
python3 --version      # need 3.11 or higher
java --version         # need Java 21
mvn --version          # need Maven 3.8+
ollama --version       # need Ollama
claude --version       # need Claude Code CLI
```

### Install Python 3.11+ (if not installed)
```bash
brew install python@3.11   # macOS
# Windows: download from https://python.org
```

### Install Ollama (if not installed)
```bash
# macOS
brew install ollama
# Windows: download installer from https://ollama.com/download
```

### Install Claude Code CLI (if not installed)
```bash
npm install -g @anthropic-ai/claude-code
```

---

## Part B — Download AI Models

These are the AI "brains" the pipeline uses. They run entirely on your machine.

**Three models, two roles:**
- **`coding-llm`** → Devstral-Small-2507 (24B, 53.6% SWE-bench) — agentic Java code editing via MLX
- **`planning-llm`** → qwen2.5-coder:14b via Ollama — Jira parsing, task planning, test writing, JSON output
- **`expert-llm`** → Claude via hai proxy (no download — uses `localhost:6655`)

> **Why not phi-4-reasoning for planning?** phi-4-reasoning is a thinking model — it spends many
> tokens on internal chain-of-thought before producing output. Locally, it exhausts its token
> budget mid-think and returns empty responses. qwen2.5-coder:14b is faster and more reliable
> for structured JSON tasks. phi-4-reasoning is still available as an alternative (see comments
> in `config/litellm.yaml`) if you need deep reasoning for complex analysis tasks.

**Why the setup differs between platforms:**
- `coding-llm` (Devstral) has an MLX build — runs via MLX on macOS (faster). `planning-llm` uses Ollama on both platforms.
- Windows uses Ollama for both models (no MLX available)

### Step 0 — Install mlx-lm (macOS only)

macOS with Homebrew Python enforces PEP 668 — `pip3 install` to the system Python is blocked.
Install `mlx-lm` as a **uv-managed global tool** so it is available on PATH without a venv:

```bash
# Install uv if you don't have it
brew install uv

# Install mlx-lm as an isolated global tool (no venv needed, no system Python conflict)
uv tool install mlx-lm

# Verify
mlx_lm.server --help
```

> **Why `uv tool install` and not `pip3 install mlx-lm`?** On macOS 12+ with Homebrew Python 3.12+,
> pip blocks global installs with "externally-managed-environment" (PEP 668). `uv tool install`
> creates its own isolated environment and puts `mlx_lm.server` and `mlx_lm.manage` on your PATH cleanly.
>
> **Why not inside the project venv?** `mlx-lm` runs as a background server process, not imported
> as a library. Installing it as a global tool via `uv tool install` keeps the project venv lean
> and means `mlx_lm.server` works without activating any venv.
>
> **Windows:** mlx-lm is not available on Windows. Skip this step entirely — Ollama handles both models.

**Models download automatically** the first time `mlx_lm.server` starts — no manual download needed.
The server startup is handled in [Part E — Start the Stack](#part-e--start-the-stack).

**You are now ready to set up the pipeline. Two steps remaining:**
1. → [Part C](#part-c--install-pipeline-dependencies) — activate venv, run `uv pip install -r requirements.txt` (one command)
2. → [Part E](#part-e--start-the-stack) — start Ollama, MLX servers, LiteLLM, and the pipeline server

| Step | macOS (Apple Silicon) | Windows |
|---|---|---|
| **1 — coding-llm** | Auto-downloaded on first `mlx_lm.server` start (~13 GB) | Pull via Ollama (~14 GB): |
| | Optional pre-download: `huggingface-cli download mlx-community/Devstral-Small-2507-4bit` | `ollama pull devstral` |
| | stored in `~/.cache/huggingface/` | stored in `C:\Users\<you>\.ollama\models\` |
| **2 — planning-llm** | Pull via Ollama (~8.5 GB): | Pull via Ollama (~8.5 GB): |
| | `ollama pull qwen2.5-coder:14b` | `ollama pull qwen2.5-coder:14b` |
| | *(or the script auto-pulls it on first run)* | *(or the script auto-pulls it on first run)* |
| | stored in `~/.ollama/models/` | stored in `C:\Users\<you>\.ollama\models\` |
| **3 — expert-llm** | Routes to `localhost:6655` (hai proxy). No download. ⚠ Proxy must be running — see note below. | Same. |

> **macOS: models download automatically.** When you run `./scripts/start_ai_models.sh` for the
> first time, `mlx_lm.server` fetches the model from HuggingFace automatically before starting.
> The optional `huggingface-cli download` commands above let you pre-download on a fast connection
> before running the server (e.g. overnight). `huggingface-cli` is included when you
> `uv tool install mlx-lm`.

> **⚠ expert-llm requires the hai proxy to be running.** The pipeline's overseer and code review
> agents call Claude via `localhost:6655`. If the proxy is not running, start it in a separate
> terminal before launching the pipeline:
> ```bash
> hai proxy start
> ```
> Verify it is up: `curl http://localhost:6655/` — should return `{"message":"Local Hai Proxy is running!"}`

> **Total disk space needed:**
> - macOS: ~22.5 GB (Devstral 13 GB MLX + qwen2.5-coder 8.5 GB Ollama)
> - Windows: ~22.5 GB (devstral 14 GB + qwen2.5-coder 8.5 GB, both Ollama)

> **Want a simpler macOS setup (one engine only)?** You can use Ollama for both models — slower
> but easier to manage. Run `ollama pull devstral && ollama pull qwen2.5-coder:14b`, then switch
> the `coding-llm` entry in `config/litellm.yaml` to use Ollama
> (`model: ollama/devstral`, `api_base: http://localhost:11434`).
> `planning-llm` already uses Ollama by default.

---

## Part C — Install Pipeline Dependencies

> **Rule of thumb — where to run what:**
>
> | Command type | Where to run | Why |
> |---|---|---|
> | `uv tool install <x>` | **Global (no venv)** | CLI tools on PATH — mlx-lm |
> | `brew install <x>` | **Global (no venv)** | macOS system tools — uv, ollama |
> | `uv pip install -r requirements.txt` | **Inside venv** | Everything the pipeline imports |
> | `ollama pull <model>` | **Global (no venv)** | Downloads Ollama models |
> | `huggingface-cli download <model>` | **Global (no venv)** | Pre-downloads MLX models |

**Everything the pipeline needs is in `requirements.txt` — one command installs it all.**

### Step 1 — Create the venv (once)

```bash
cd ~/nexusdev/hybrid-agent-pipeline

# Let uv pick the best available Python automatically:
uv venv .venv
# Or pin a specific version if you need one:
# uv venv .venv -p 3.11.14
# python3 -m venv .venv      # alternative if uv not available
```

> **Which Python version to use?** Run `uv python list` to see what is installed on your machine.
> Use the version that is already downloaded (shown with a real path, not `<download available>`).
> Example: `uv venv .venv -p 3.11.14` if `cpython-3.11.14` shows a local path in the list.

### Step 2 — Activate and install (one command inside venv)

```bash
# macOS/Linux:
source .venv/bin/activate

# Windows:
# .venv\Scripts\activate

# Install everything:
uv pip install -r requirements.txt
```

That's it. `requirements.txt` includes: LangGraph, LangChain, FastAPI, LiteLLM proxy,
Pydantic, python-dotenv, Jira client, and all other pipeline dependencies.

> **Optional — Langflow** (visual workflow editor): uncomment `langflow>=1.0.0` in
> `requirements.txt`, then re-run `uv pip install -r requirements.txt` inside the venv.

> The `.venv` folder is already in `.gitignore` — it will not be committed.
> Always activate the venv before running any pipeline command (`source .venv/bin/activate`).

### Jira Connection — Choose One Backend

The pipeline supports two ways to talk to Jira. Set `JIRA_BACKEND` in your `.env` to select.

| | MCP (default — recommended) | Direct Client |
|---|---|---|
| **How it works** | Calls `mcp-atlassian` MCP server via `uvx` — the same server Claude Code already uses | Calls the Jira REST API directly via `atlassian-python-api` |
| **Extra install** | None — `uvx` comes with `uv` (already installed) | Already in `requirements.txt` — no extra install needed |
| **`.env` setting** | `JIRA_BACKEND=mcp` | `JIRA_BACKEND=client` |
| **When to use** | You already have `mcp-atlassian` configured for Claude Code | You prefer a simpler setup or mcp-atlassian is not available |

**If you already have mcp-atlassian working with Claude Code** (which you do), just leave `JIRA_BACKEND=mcp` in your `.env` — no extra install needed.

> **How the MCP backend works under the hood:**
> `tools/jira_mcp.py` spawns `uvx mcp-atlassian` as a subprocess, sends it a JSON-RPC call
> (`tools/call` → `jira_get_issue`), and parses the response. The same credentials in `.env`
> (`JIRA_URL`, `JIRA_USER`, `JIRA_TOKEN`) are passed as CLI flags to the subprocess — no
> separate MCP server process needs to be running. To switch to the direct REST client at any
> time, change `JIRA_BACKEND=client` in `.env` and restart.

### Optional Extras

**Langflow** (visual workflow editor, optional): uncomment `langflow>=1.0.0` in
`requirements.txt`, then re-run `uv pip install -r requirements.txt` inside the venv.

---

## Part D — Configure API Keys

### Step 1 — Create your `.env` file
```bash
cd ~/nexusdev/hybrid-agent-pipeline
cp .env.example .env
```

### Step 2 — Edit `.env` with your values
Open `~/nexusdev/hybrid-agent-pipeline/.env` in any text editor:

```
# Your SAP Jira instance URL (only needed for Jira ticket mode)
JIRA_URL=https://jira.tools.sap

# Your SAP email address
JIRA_USER=your.name@sap.com

# Your Jira personal API token (see below for how to generate one)
JIRA_TOKEN=paste-your-token-here
```

**How to get your Jira personal API token:**

1. Open Jira in your browser and log in
2. Click your **profile avatar** (top-right corner)
3. Go to **Profile** → **Personal Access Tokens** (or **Security** → **API tokens** depending on your Jira version)
4. Click **Create token** / **Create API token**
5. Give it a name (e.g. `hybrid-agent-pipeline`) and set an expiry
6. Copy the token — you only see it once
7. Paste it as `JIRA_TOKEN=<your-token>` in `.env`

> **Note:** On SAP internal Jira, the path is usually:
> Profile → Personal Access Tokens → Create token

> **Plain text mode:** If you only use the "Plain Text" input mode, you can skip the Jira config entirely.

### Step 3 — LiteLLM model routing (cross-platform)

Open `~/nexusdev/hybrid-agent-pipeline/config/litellm.yaml`:

**macOS (Apple Silicon):** The default config is already correct — `planning-llm` uses Ollama (qwen2.5-coder:14b) and `coding-llm` uses MLX on `:13002`. No changes needed.

**Windows:** Both models need to switch from MLX to Ollama. Update `litellm.yaml`:
```yaml
# planning-llm on Windows (already uses Ollama by default — no change needed):
# - model_name: planning-llm
#   litellm_params:
#     model: ollama/qwen2.5-coder:14b
#     api_base: http://localhost:11434

# coding-llm on Windows:
- model_name: coding-llm
  litellm_params:
    model: ollama/devstral
    api_base: http://localhost:11434
```

### Step 4 — Configure your coding folder

The pipeline needs to know where your source repositories live so it can scan them for
feasibility analysis and create git worktrees for coding.

Open `.env` and set `LOCAL_DEV_CODE_BASE` to your repos folder:

```bash
# Default — repos are directly inside ~/nexusdev:
LOCAL_DEV_CODE_BASE=~/nexusdev

# Example: repos inside ~/projects
LOCAL_DEV_CODE_BASE=~/projects

# Example: shared workspace
LOCAL_DEV_CODE_BASE=/workspace/myteam
```

**The pipeline expects these repos as direct subfolders of `LOCAL_DEV_CODE_BASE`:**

| Repo subfolder | Used by |
|---|---|
| `sourcing-event-service/` | Main Java CAP service — code changes, tests, checkstyle |
| `onesourcing-lib/` | Shared library |
| `sourcing-event-ui/` | Event UI |
| `sourcing-supplier-ui/` | Supplier UI |
| `sourcing-template-ui/` | Template UI |

> Repos that don't exist at their expected path are silently skipped during feasibility
> scanning — the pipeline only works on repos it can find.

**If a repo lives in a non-standard location** (not under `LOCAL_DEV_CODE_BASE`), override
it individually with a `REPO_<name>` variable:

```bash
# Override one repo path (dashes in name become underscores):
REPO_sourcing_event_service=/Users/me/different-location/sourcing-event-service
REPO_onesourcing_lib=/workspace/shared/onesourcing-lib
```

Any repo not overridden falls back to `LOCAL_DEV_CODE_BASE/<repo-name>`.

---

## Part E — Start the Stack

Open **3 terminal windows** (or tmux/iTerm tabs). Terminal 1 differs by platform — Terminals 2 and 3 are the same on all platforms.

### Terminal 1 — Start the inference engine

| macOS (Apple Silicon) | Windows |
|---|---|
| MLX LM serves coding-llm only; planning-llm runs via Ollama | Ollama serves both models |
| `./scripts/start_ai_models.sh` | `OLLAMA_KEEP_ALIVE=0 OLLAMA_NUM_PARALLEL=2 ollama serve` |
| Starts one MLX server (`:13002`, coding-llm) + LiteLLM proxy (`:4000`) automatically | Ollama listens on port 11434; LiteLLM must be started separately (Terminal 2) |
| Waits until all servers are ready before exiting | Keep this running |

> **macOS shortcut:** `./scripts/start_ai_models.sh` handles Terminal 1 AND Terminal 2 in one command — it starts MLX servers AND LiteLLM. Run it from anywhere; venv activation is not required (the script activates it internally for LiteLLM).

**macOS manual alternative** (if you prefer separate terminals instead of the script):
```bash
# coding-llm only — planning-llm runs via Ollama (no MLX server needed for it)
mlx_lm.server --model mlx-community/Devstral-Small-2507-4bit --port 13002 --host 127.0.0.1
```

### Terminal 2 — Start LiteLLM proxy

> **macOS users who ran `./scripts/start_ai_models.sh`:** LiteLLM is already running. Skip this terminal.

```bash
cd ~/nexusdev/hybrid-agent-pipeline
source .venv/bin/activate
litellm --config config/litellm.yaml --port 4000
```
Wait until you see: `LiteLLM proxy running on port 4000`

### Terminal 3 — Start the pipeline server

```bash
cd ~/nexusdev/hybrid-agent-pipeline
source .venv/bin/activate
uvicorn main:app --host 127.0.0.1 --port 7000 --reload
```
Wait until you see: `Application startup complete.`

### Verify everything is working
```bash
curl http://localhost:13002/v1/models   # macOS: should list devstral-2507
curl http://localhost:11434/api/tags    # should list qwen2.5-coder:14b
curl http://localhost:11434/api/tags    # Windows: should list ollama models
curl http://localhost:4000/health       # should return {"status":"healthy"}
curl http://localhost:4000/v1/models    # should list planning-llm, coding-llm, expert-llm
curl http://localhost:7000/             # should return "Agent Pipeline"
```

### Stopping the stack

```bash
# Stop MLX servers + LiteLLM in one command (macOS):
./scripts/stop_ai_models.sh

# Stop the pipeline server:
pkill -f "uvicorn main:app"
# or just Ctrl+C in Terminal 3
```

> Re-running `./scripts/start_ai_models.sh` after stopping is safe — it skips any service
> that is already running, so you can restart individual components without conflicts.

---

## Part F — VS Code Integration (Continue.dev)

Continue.dev gives you local AI inline completions and a chat sidebar directly in VS Code,
using the same `planning-llm` and `coding-llm` models as the pipeline — no extra setup needed
once LiteLLM is running.

### Step 1 — Install the extension

Open VS Code → Extensions (`⌘+Shift+X`) → search **Continue** → install `Continue.continue`

Or from terminal:
```bash
code --install-extension Continue.continue
```

### Step 2 — Apply the config

The config is already written to `~/.continue/config.yaml` for you. If you need to reset it:

```bash
cp ~/nexusdev/hybrid-agent-pipeline/config/continue-config.yaml ~/.continue/config.yaml
```

### Step 3 — Reload Continue in VS Code

Open the command palette (`⌘+Shift+P`) → **Continue: Reload Config**
Or just restart VS Code.

### What you get

| Feature | Model used | How to trigger |
|---|---|---|
| **Inline autocomplete** | `planning-llm` (qwen2.5-coder:14b) | Type code — completions appear automatically |
| **Chat sidebar** | `planning-llm` or `coding-llm` (your choice) | `⌘+L` to open, select model from dropdown |
| **Edit selection** | `planning-llm` or `coding-llm` | Select code → `⌘+I` → type instruction |
| **Claude Expert** | `expert-llm` (via hai) | Select "Claude Expert (via hai)" in model dropdown |

### Switching models in the sidebar

The model dropdown at the bottom of the Continue chat panel lists all three:
- **Local (planning-llm)** — default; fast responses for questions, explanations, test writing
- **Local (coding-llm / Devstral)** — use for multi-file edit tasks from the sidebar
- **Claude Expert (via hai)** — escalate for architecture questions or complex debugging

> **Prerequisite:** LiteLLM must be running (`./scripts/start_ai_models.sh`) before Continue
> can reach any model. If the sidebar shows a connection error, check that port 4000 is up:
> `curl http://localhost:4000/health`

### Terminal command alternative (no extension)

If you prefer the terminal over the VS Code extension, you can also drive Continue from the CLI:

```bash
# Ask a question about code in context
npx continue chat "What does this handler do?" --context src/main/java/...Handler.java

# Or use the pipeline's CLI directly for full agentic tasks
python ~/nexusdev/hybrid-agent-pipeline/main.py --text "Explain the UOM validation logic"
```

---

## Part G — Open the Web UI

Open your browser and go to:
```
http://localhost:7000/ui/index.html
```

You will see the pipeline manager with a **+ New Task** button.

> **First time?** If `LOCAL_DEV_CODE_BASE` is not set, a setup overlay appears automatically.
> Enter the path to your coding folder (e.g. `~/nexusdev`) and click **Save & Continue**.

---

## Part G.1 — API Reference (Swagger UI)

FastAPI exposes interactive API documentation automatically — no extra setup needed.

| URL | Purpose |
|---|---|
| `http://localhost:7000/docs` | **Swagger UI** — interactive docs, try any endpoint directly from the browser |
| `http://localhost:7000/redoc` | **ReDoc** — clean reference view, good for reading |
| `http://localhost:7000/openapi.json` | Raw OpenAPI 3.0 schema — import into Postman, Insomnia, or any API client |

**Swagger UI lets you:**
- See all endpoints grouped by resource (`pipeline`, `sessions`, `config`)
- Expand any endpoint to read its request/response schema
- Click **Try it out** → fill parameters → **Execute** to call the API live
- Copy the generated `curl` command for use in scripts or troubleshooting

**Useful endpoints to explore in Swagger:**

```
GET  /config                  → check current LOCAL_DEV_CODE_BASE and which repos are found
POST /config                  → update the coding folder path without restarting the server
GET  /sessions                → list all past pipeline runs
GET  /sessions/{id}           → full detail of a past run (log, diffs, ticket data)
GET  /pipeline/list           → all currently active (in-memory) pipelines
GET  /pipeline/{id}           → live state of a running pipeline
POST /pipeline/{id}/approve   → approve requirements from the command line
POST /pipeline/{id}/feedback  → send feedback to re-parse requirements
```

---

## Part H — Run Your First Pipeline

### Option 1: Using a Jira ticket

1. Click **+ New Task**
2. Make sure the **Jira Ticket** tab is selected
3. Enter a ticket ID (e.g. `ARBSS-12345`)
4. Click **Start Pipeline**

### Option 2: Using plain text requirements

1. Click **+ New Task**
2. Click the **Plain Text** tab
3. Paste your requirements, for example:
   ```
   We need to add a Unit of Measure (UOM) field to sourcing event items.
   The field should be visible in the item creation form, stored in the database,
   and validated as non-empty when the event is published.
   ```
4. Click **Start Pipeline**

### The approval step

After the pipeline parses your requirements, it will **pause and show you**:
- A summary of what it understood
- A list of acceptance criteria it extracted
- The subtasks it plans to implement

You have two choices:
- **Approve & Proceed** — looks good, start coding
- **Send Feedback & Re-Parse** — type a correction and it will re-parse

### Watching the pipeline run

The stage bar at the top shows 14 stages. Green ✓ = done, spinning ⟳ = active, ○ = waiting.
The live log below streams what each agent is doing in real time.

### Running multiple pipelines at once

Click **+ New Task** again while a pipeline is running. Each pipeline gets its own tab.
They run in parallel (subject to your machine's RAM — see Troubleshooting).

---

## Part I — CLI Mode (Alternative to UI)

```bash
cd ~/nexusdev/hybrid-agent-pipeline

# Jira ticket mode
python main.py --ticket ARBSS-12345

# Plain text mode
python main.py --text "Add a priority field to sourcing events with values LOW/MEDIUM/HIGH"
```

The CLI will pause at the approval step and print the parsed requirements.
Type `APPROVE` to proceed, or type feedback to re-parse.

---

## Part J — Visual Workflow Editor (Optional)

Langflow gives you a drag-and-drop canvas to see and edit the agent topology visually.

```bash
langflow run
```

Open: `http://localhost:7860`

> **Tip:** Use Langflow to prototype adding a new agent. Once you're happy with the topology,
> translate the changes into `graph.yaml` — that's what the pipeline actually runs from.

---

## Part K — Adding a New Agent

This is a 3-step process:

**Step 1 — Create the agent file**
```bash
cat > ~/nexusdev/hybrid-agent-pipeline/pipeline/agents/my_new_agent.py << 'EOF'
from pipeline.state import PipelineState

def run(state: PipelineState) -> dict:
    # your logic here
    return {
        "log_events": ["[my_new_agent] done"],
        "status": "running",
    }
EOF
```

**Step 2 — Add it to `graph.yaml`**
```yaml
# Under nodes:
- name: my_new_agent
  function: pipeline.agents.my_new_agent.run
  model: local

# Under edges — replace the old A→B edge with A→my_new_agent, my_new_agent→B:
- from: previous_agent
  to: my_new_agent
- from: my_new_agent
  to: next_agent
```

**Step 3 — Restart the server**
```bash
# Ctrl+C in Terminal 4, then:
uvicorn main:app --host 127.0.0.1 --port 7000 --reload
```

Done. No Python graph code changes needed.

**To remove an agent:** delete its `nodes:` entry and update `edges:` to skip it.

---

## Part L — Smoke Testing the Installation

Run these checks after completing Parts A–D to verify everything is wired correctly
**before** starting a real pipeline run. All commands assume your venv is activated.

### 1 — Verify Python imports

```bash
cd ~/nexusdev/hybrid-agent-pipeline
source .venv/bin/activate

python3 -c "
from pipeline.graph_loader import build_graph
build_graph('graph.yaml')
print('✓ graph_loader — graph compiled OK')
"

python3 -c "
from pipeline.agents.code_reviewer import run
from pipeline.agents.code_worker import run
from pipeline.agents.checkstyle_checker import run, decide_after_code
from tools.build_tools import run_checkstyle, parse_checkstyle_xml
print('✓ all agent imports OK')
"
```

Expected output: two lines starting with `✓`. Any `ModuleNotFoundError` means a dependency
is missing — run `uv pip install -r requirements.txt` again inside the venv.

### 2 — Verify LiteLLM proxy

Start the AI stack first (`./scripts/start_ai_models.sh`), then:

```bash
# LiteLLM health
curl http://localhost:4000/health
# Expected: {"status":"healthy"}

# All three aliases registered
curl -s http://localhost:4000/v1/models | python3 -m json.tool | grep '"id"'
# Expected: "id": "planning-llm", "id": "coding-llm", "id": "expert-llm"
```

### 3 — Verify MLX servers (macOS only)

```bash
curl -s http://localhost:13002/v1/models | python3 -m json.tool
# Expected: model entry for devstral-2507
curl -s http://localhost:11434/api/tags | python3 -m json.tool | grep qwen
# Expected: qwen2.5-coder:14b listed
```

### 4 — End-to-end quick test (plain text mode, no Jira needed)

```bash
cd ~/nexusdev/hybrid-agent-pipeline
source .venv/bin/activate

python3 main.py --text "Add a hello world log message to the startup of the service"
```

The pipeline will:
1. Parse the requirement and pause for approval — type `APPROVE`
2. Run feasibility scan (reads local repos)
3. Stop at task_planner (no real coding happens without matching repos)

This validates the full graph executes without errors.

### 5 — Verify the Web UI

```bash
# Start the server (if not running)
uvicorn main:app --host 127.0.0.1 --port 7000

# In another terminal:
curl http://localhost:7000/
# Expected: HTML with "Agent Pipeline"

curl http://localhost:7000/pipeline/list
# Expected: []
```

Then open `http://localhost:7000/ui/index.html` in your browser — you should see the
pipeline manager with a `+ New Task` button.

---

## Part L.1 — Running Automated Tests

The project includes an automated test suite that verifies graph wiring, registry resolution,
cache scoping, and agent behavior without requiring AI models to be running.

### Run all tests

```bash
./scripts/run_tests.sh
```

This script:
1. Creates an isolated `.venv-test` (separate from your development `.venv`)
2. Installs all dependencies from `requirements.txt` + pytest
3. Runs all test files in `tests/`
4. Deletes `.venv-test` after completion
5. Reports pass/fail with exit code

### Options

```bash
./scripts/run_tests.sh -v           # verbose output (show each test name)
./scripts/run_tests.sh -k cache     # run only tests matching "cache"
./scripts/run_tests.sh -k structural # run only structural tests
./scripts/run_tests.sh --tb=long    # full tracebacks on failure
```

### Test files

| File | What it tests |
|------|--------------|
| `tests/test_structural.py` | Graph builds, AgentRegistry, routing functions, fallback agents |
| `tests/test_cache.py` | Semantic cache scoping (cross-scope isolation) |
| `tests/test_registry.py` | Agent/Tool registry registration and lookup |
| `tests/test_state.py` | Pipeline state validation |
| `tests/test_jira_parser_feedback.py` | Jira parser feedback loop (approval_feedback consumed) |

### When to run tests

- After any code change to agents, tools, or core modules
- After upgrading dependencies (`uv pip install -r requirements.txt`)
- Before committing to verify nothing is broken

---

## Part M — Troubleshooting

### "Connection refused" on port 13002 / 4000 / 7000
Check that all 4 terminals are still running. Check which failed and restart it.

### `zsh: command not found: litellm` (or litellm not found after activating venv)

`litellm` is installed inside the project venv — it won't be found if the venv isn't
active or if `requirements.txt` hasn't been installed yet.

**Step 1 — Check if venv is active:**
Your prompt should show `(.venv)`. If not:
```bash
cd ~/nexusdev/hybrid-agent-pipeline
source .venv/bin/activate
```

**Step 2 — Check if litellm is installed in the venv:**
```bash
which litellm          # should show .../hybrid-agent-pipeline/.venv/bin/litellm
litellm --version
```

**Step 3 — If not installed, run the one-command install:**
```bash
uv pip install -r requirements.txt
```

**Step 4 — If the venv itself is broken** (e.g. `Python interpreter not found` error):
```bash
# Find available Python versions:
uv python list
# Pick one that shows a real local path (not "<download available>"), e.g. cpython-3.11.14
# Recreate the venv:
deactivate
rm -rf .venv
uv venv .venv -p 3.11.14   # replace 3.11.14 with whatever version you found
source .venv/bin/activate
uv pip install -r requirements.txt
```

### Out of memory / system very slow
Your machine is running low on RAM. Options:
1. Close other applications
2. Reduce to Ollama-only: comment out both MLX blocks in `config/litellm.yaml` and uncomment the Ollama fallback section
3. Do not run more than 2 parallel pipelines at once

### Ollama model not found
```bash
ollama list      # check what's installed
ollama pull devstral
ollama pull qwen2.5-coder:14b
```

### MLX model not found (macOS)

`mlx_lm.server` downloads models automatically on first start. If a model fails to load:

```bash
# Pre-download manually using huggingface-cli (included with mlx-lm)
# coding-llm only — planning-llm uses Ollama (ollama pull qwen2.5-coder:14b)
huggingface-cli download mlx-community/Devstral-Small-2507-4bit
```

Models are cached in `~/.cache/huggingface/`. If the cache is corrupted, delete the model
folder there and re-run the server to trigger a fresh download.

### Jira connection fails
- Check `JIRA_URL`, `JIRA_USER`, `JIRA_TOKEN` in `.env`
- Verify you can reach Jira in your browser
- Try plain text mode instead — it works without Jira

### Claude review step hangs
The `code_reviewer` agent shells out to `claude --print`. Make sure:
- `claude --version` works in your terminal
- The hai proxy is running: `curl http://localhost:6655/`

### Pipeline stuck at "awaiting_approval"
Open the UI and look for the approval panel. Click **Approve & Proceed** or send feedback.
In CLI mode, type `APPROVE` when prompted.

### checkstyle violations keep coming back
The model is generating style violations it can't fix. Try:
1. Looking at the violation details in the log (they are injected as context)
2. Reducing the scope of the task — fewer files per run
3. For persistent issues, fix manually in the worktree: `ls /tmp/agent-worktrees/`

---

## Part N — Session History & Long-Term Memory

### Pipeline UI — Session History

Every completed, failed, or paused pipeline run is automatically saved to `sessions.db`
(SQLite file in the repo root). Sessions survive server restarts.

**Opening the history panel:**
1. Click the **⏱ History** button in the top-right of the pipeline UI
2. A panel slides in from the right listing all past sessions, newest first
3. Each entry shows: label, status, quality score, date

**What you can do from the history panel:**

| Action | When available | What happens |
|---|---|---|
| **Open** | Any completed/failed session | Opens as a read-only tab showing log replay, ticket data, and diffs |
| **Resume** | `awaiting_approval` sessions only | Reloads the session into an active tab with the approval panel |
| **Delete** | Any session | Removes from history (does not affect worktrees) |

**Read-only tabs** (opened from history) show a `📋 read-only · from history` badge and
display all log events and ticket data, but cannot approve/send feedback.

**`awaiting_approval` sessions after server restart:**
When the server starts, it automatically restores any paused sessions from `sessions.db`
back into memory. Refresh the browser after a restart to see restored sessions in the tab bar.

**API access:**
```bash
# List past sessions (newest first)
curl http://localhost:7000/sessions

# Get full session detail (log events, ticket data, code diffs)
curl http://localhost:7000/sessions/<session-id>

# Delete a session
curl -X DELETE http://localhost:7000/sessions/<session-id>
```

**Where sessions are stored:** `~/nexusdev/hybrid-agent-pipeline/sessions.db`
This file is in `.gitignore` — it stays local and is never committed.

---

### Continue.dev — VS Code Chat Session History

Continue.dev stores all your VS Code chat sessions locally and can surface them in the
sidebar. This is already configured in `~/.continue/config.yaml`.

**Viewing past sessions in VS Code:**
1. Open the Continue sidebar (`⌘+L`)
2. Look for the **Past Sessions** section below the chat input
3. Click any past session to resume the conversation with full context

Sessions are stored in `~/.continue/sessions/sessions.json` — local, private, no cloud sync.

**Note:** Continue.dev sessions (VS Code chat) and pipeline runs (agent pipeline UI) are
separate stores. Continue tracks your code conversations; `sessions.db` tracks pipeline
execution history.

---

## Port Reference

| Service | Port | Status check |
|---|---|---|
| MLX LM coding-llm (macOS) | 13002 | `curl http://localhost:13002/v1/models` |
| Ollama | 11434 | `curl http://localhost:11434/api/tags` |
| LiteLLM proxy | 4000 | `curl http://localhost:4000/health` |
| hai proxy (SAP Claude) | 6655 | `curl http://localhost:6655/` |
| Pipeline server + UI | 7000 | `curl http://localhost:7000/` |
| Langflow editor | 7860 | open browser |

---

## Windows-Specific Notes

1. Skip the MLX LM steps (Terminal 2a and 2b) — not available on Windows
2. In `config/litellm.yaml`, uncomment the Ollama `local` section and comment out the MLX section
3. Use PowerShell or Windows Terminal for all commands
4. Replace `~` with `%USERPROFILE%` in paths (e.g. `%USERPROFILE%\nexusdev\...`)
5. Scripts in `scripts/` are bash — on Windows run the commands inside them manually
6. Ollama on Windows: download from https://ollama.com/download/windows
