# Dependency Upgrade Guide

This document covers how to upgrade each dependency in this project to the latest stable version,
what to watch out for when upgrading, and how to verify upgrades don't break anything.

---

## How to Check What Needs Upgrading

```bash
cd ~/nexusdev/hybrid-agent-pipeline

# Show all outdated packages with current vs latest versions
pip list --outdated

# Or use pip-review for a cleaner view
pip install pip-review
pip-review

# Check a specific package
pip index versions langgraph
pip index versions litellm
```

---

## Upgrade All Dependencies at Once (safe approach)

```bash
# 1. Create a clean virtual environment first (always upgrade in a venv)
python3 -m venv .venv
source .venv/bin/activate          # macOS/Linux
# .venv\Scripts\activate           # Windows

# 2. Install current deps
pip install -r requirements.txt

# 3. Upgrade everything
pip install --upgrade -r requirements.txt

# 4. Regenerate a pinned lockfile
pip freeze > requirements.lock     # use this for reproducible installs

# 5. Run smoke test
python -c "from pipeline.graph_loader import build_graph; build_graph('graph.yaml'); print('OK')"
```

---

## Per-Dependency Upgrade Notes

### `langgraph`
```bash
pip install --upgrade langgraph
```
**Watch for:**
- `Send` API signature changes — check [LangGraph changelog](https://github.com/langchain-ai/langgraph/releases)
- `StateGraph` compilation API (`graph.compile()`) — occasionally changes between minor versions
- `stream_mode` values for `graph.stream()` — check if `"values"` still valid
- Breaking changes are noted in their CHANGELOG.md; always read before upgrading past a minor version

**Verify after upgrade:**
```bash
python -c "from pipeline.graph_loader import build_graph; g = build_graph('graph.yaml'); print('graph OK')"
```

---

### `langchain-openai` and `langchain-core`
```bash
pip install --upgrade langchain-openai langchain-core
```
**Watch for:**
- `ChatOpenAI` constructor kwargs — `base_url` and `api_key` param names are stable but check on major version bumps
- `HumanMessage` import path — has moved between `langchain_core.messages` and `langchain.schema` in the past; current location (`langchain_core.messages`) is the stable one
- LangChain runs a weekly release cycle — patch versions are usually safe; minor versions occasionally rename things

**Verify:**
```bash
python -c "from langchain_openai import ChatOpenAI; from langchain_core.messages import HumanMessage; print('langchain OK')"
```

---

### `litellm`
```bash
pip install --upgrade 'litellm[proxy]'
```
**Watch for:**
- `os.environ/VAR_NAME` syntax in `config/litellm.yaml` — this is LiteLLM's env var interpolation syntax; confirm it still works after upgrade by checking their [proxy config docs](https://docs.litellm.ai/docs/proxy/configs)
- Model name format changes — if `anthropic/claude-sonnet-4-5` stops resolving, check [LiteLLM model list](https://docs.litellm.ai/docs/providers/anthropic)
- Config file schema changes — LiteLLM occasionally renames top-level keys in the YAML

**Verify after upgrade:**
```bash
litellm --config config/litellm.yaml --port 4000 &
sleep 3
curl http://localhost:4000/health
curl -s http://localhost:4000/v1/models | python3 -m json.tool
kill %1
```

---

### `fastapi` and `uvicorn`
```bash
pip install --upgrade fastapi uvicorn[standard]
```
**Watch for:**
- FastAPI follows Pydantic v2 — if you also upgrade `pydantic`, ensure `BaseModel` usage in `main.py` still works
- `lifespan` context manager API is stable since FastAPI 0.93 — safe to upgrade freely within 0.x
- No breaking changes expected for the endpoints used here

**Verify:**
```bash
uvicorn main:app --host 127.0.0.1 --port 7001 &
sleep 2
curl http://localhost:7001/
kill %1
```

---

### `sse-starlette`
```bash
pip install --upgrade sse-starlette
```
**Watch for:**
- `EventSourceResponse` import path — has been stable at `sse_starlette.sse`
- Starlette version compatibility — `sse-starlette` pins a Starlette version range; upgrading FastAPI may pull a newer Starlette that conflicts

**Verify:** Run a pipeline and confirm the live log streams in the UI.

---

### `pydantic`
```bash
pip install --upgrade pydantic
```
**Watch for:**
- Pydantic v1 → v2 was a major breaking change (already on v2 if you installed recently)
- Within v2: `BaseModel` field validators and `model_config` are stable
- No custom validators used in this project — upgrade is low risk

---

### `pyyaml`
```bash
pip install --upgrade pyyaml
```
**Watch for:** PyYAML is extremely stable. Safe to upgrade freely.

---

### `python-dotenv`
```bash
pip install --upgrade python-dotenv
```
**Watch for:** API is stable across all versions. Safe to upgrade freely.

---

### `atlassian-python-api`
```bash
pip install --upgrade atlassian-python-api
```
**Watch for:**
- `Jira.issue()` response structure — Jira Cloud vs Server may differ slightly after upgrades
- Authentication changes — if SAP Jira upgrades its server version, the API token auth method may change
- Check the [CHANGELOG](https://github.com/atlassian-api/atlassian-python-api/blob/master/CHANGELOG) for breaking changes to `Jira` class methods

**Verify:**
```bash
python -c "from atlassian import Jira; print('atlassian OK')"
```

---

### `langchain-mcp-adapters` and `mcp`
```bash
pip install --upgrade langchain-mcp-adapters mcp
```
**Watch for:**
- MCP protocol is still evolving — minor version bumps may change tool schema format
- `load_mcp_tools` and `MultiServerMCPClient` API surface may change
- Only affects Jira Parser agent — test with a real ticket after upgrading

---

### `mlx-lm` (macOS only)
```bash
pip install --upgrade mlx-lm
```
**Watch for:**
- Model format compatibility — new MLX versions occasionally change quantization format; if a model stops loading, re-download it:
  ```bash
  python3 -m mlx_lm.manage --download mlx-community/Qwen2.5-Coder-14B-Instruct-4bit
  ```
- Server CLI flags — `--model`, `--port`, `--host` flags are stable; check release notes for new options
- Requires macOS 14+ and Apple Silicon (M1 or later)

**Verify:**
```bash
python3 -m mlx_lm.server --model mlx-community/Qwen2.5-Coder-14B-Instruct-4bit --port 8080 &
sleep 5
curl http://localhost:8080/v1/models
kill %1
```

---

### `langflow` (optional visual editor)
```bash
pip install --upgrade langflow
```
**Watch for:**
- Langflow has frequent releases with UI breaking changes
- Custom components (if you registered any) may need updating after major version bumps
- Safe to stay 1–2 minor versions behind if it's working

---

## Ollama and Model Updates

Ollama is separate from pip — update it and its models independently:

```bash
# Update Ollama itself
brew upgrade ollama           # macOS
# Windows: download new installer from https://ollama.com/download

# Check installed models and their versions
ollama list

# Update a model to latest (re-pulls the tag, gets newest version)
ollama pull devstral
ollama pull qwen2.5-coder:14b

# Check what version of a model you have
ollama show devstral
ollama show qwen2.5-coder:14b
```

**Watch for:**
- Model capability changes between versions — a new `devstral` may require different prompting
- Context window changes — if a new model version supports longer context, update `OLLAMA_NUM_CTX` if set
- After pulling a new model version, run one end-to-end pipeline test before relying on it

---

## LiteLLM Config: `os.environ/VAR_NAME` Syntax

The `config/litellm.yaml` uses LiteLLM's env var interpolation for the hai API key:

```yaml
api_key: os.environ/HAI_API_KEY
```

This is LiteLLM's documented syntax for reading credentials from environment variables. If after
a LiteLLM upgrade this stops working, the alternative is to set the env var before starting:

```bash
export HAI_API_KEY=$(grep HAI_API_KEY .env | cut -d= -f2)
litellm --config config/litellm.yaml --port 4000
```

Or switch to LiteLLM's newer `${HAI_API_KEY}` interpolation syntax if that becomes standard.

---

## Recommended Upgrade Cadence

| Dependency | How often | Notes |
|---|---|---|
| `langgraph`, `langchain-*` | Monthly | Fast-moving; check changelog each time |
| `litellm` | Monthly | Weekly releases; patch versions are safe |
| `fastapi`, `uvicorn` | Quarterly | Very stable within 0.x |
| `pydantic`, `pyyaml`, `python-dotenv` | Quarterly | Extremely stable |
| `atlassian-python-api` | When Jira issues appear | Only update if auth breaks |
| `mlx-lm` | When new models need it | Tied to model format |
| `ollama` (binary) | Monthly | Check release notes |
| Ollama models | As needed | Pull new version when improvements are relevant |
| `langflow` | Optional | Only if you use the visual editor actively |

---

## After Any Upgrade — Full Smoke Test

```bash
cd ~/nexusdev/hybrid-agent-pipeline

# 1. Graph compiles cleanly
python -c "from pipeline.graph_loader import build_graph; build_graph('graph.yaml'); print('graph OK')"

# 2. All imports resolve
python -c "
import pipeline.agents.jira_parser
import pipeline.agents.plain_text_input
import pipeline.agents.requirements_approval
import pipeline.agents.checkstyle_checker
import pipeline.agents.coverage_checker
import pipeline.agents.code_reviewer
import pipeline.agents.review_implementer
import pipeline.agents.final_gate
print('all agents OK')
"

# 3. FastAPI starts
uvicorn main:app --host 127.0.0.1 --port 7001 &
sleep 2
curl -s http://localhost:7001/ && echo "API OK"
kill %1

# 4. LiteLLM health (requires Ollama running)
litellm --config config/litellm.yaml --port 4001 &
sleep 3
curl -s http://localhost:4001/health && echo "LiteLLM OK"
kill %1
```
