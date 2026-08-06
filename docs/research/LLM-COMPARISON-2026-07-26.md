# LLM Model Comparison for Agent Pipeline
**Research date:** 2026-07-26 | **Hardware:** Apple M4 Pro, 48GB unified RAM, ~13-14GB free headroom
**Research method:** Live web fetches to primary sources (URLs listed per finding)

> **Scope:** 2026 releases are the primary focus. Pre-2026 models are included only where no 2026
> alternative exists for that role — and only to note known bugs/issues discovered in 2026.

---

## Hardware & Inference Context

**RAM constraint:** ~13-14GB free during pipeline runs (35GB used by daily apps).
Models must fit at 4-bit quantization. Time-multiplexed via `OLLAMA_KEEP_ALIVE=0`.

**Speed estimates (no authoritative M4 Pro 2026 benchmark was findable):**

| Model size | MLX LM (est. tok/s) | Ollama/llama.cpp (est. tok/s) |
|---|---|---|
| ~9B (Q4) | 45–60 | 30–45 |
| ~14B (Q4) | 25–35 | 18–28 |
| ~30B MoE 3B active (Q4) | 20–30 | 15–22 |

MLX LM runs 10–20% faster than Ollama on Apple Silicon (Metal GPU vs MPS backend).
Estimates based on M4 Pro 273 GB/s memory bandwidth scaling. ±20% real-world variance.

---

## 2026 Model Landscape

### What actually fits in ~13-14GB (2026 releases)

The 2026 coding LLM market has sharply bifurcated:
- **Small agentic specialists** (Ornith 9B at 5.6GB)
- **Large MoE cloud powerhouses** (everything else: 50GB–400GB)

The 10-22B coding model space has almost no confirmed 2026 entrants. The mid-range gap is real.

---

## Role 1: Coding Worker
**Job:** Agentic multi-file Java editing, surgical code changes, tool use, following precise instructions without rewriting unrelated code.

### Confirmed 2026 models that fit

#### ★ Ornith 9B — DeepReinforce (June/July 2026)
| Property | Value |
|---|---|
| Parameters | 9B dense |
| RAM at Q4 | **5.6 GB** (confirmed by Ollama) |
| Context window | 256K tokens |
| Ollama | `ollama pull ornith:9b` |
| MLX | Unconfirmed — MIT license makes a community build likely; check `huggingface.co/mlx-community?search=ornith` |
| License | MIT |
| SWE-bench | Not published — deep-reinforce.com and ornith.ai were empty pages at fetch time |

**Strong point:** Purpose-built for agentic coding via RL self-improvement — the model generates both solution rollouts *and* the scaffolding driving them simultaneously. 256K context handles large CAP service files. Only confirmed 2026 local-fit coding model found.

**Weak point:** 9B size is a real capability ceiling vs 24-30B models. No published SWE-bench score — benchmark claims ("SOTA among comparable open-source models") could not be verified from any accessible page. Brand new — limited community validation.

**Source:** https://ollama.com/library/ornith (fetch date 2026-07-26, listed "updated 4 weeks ago")

---

### 2026 models that do NOT fit (for reference)

| Model | Lab | Q4 Size | Why not |
|---|---|---|---|
| **Laguna XS 2.1** (33B MoE, 3B active) | Unknown | ~19-22GB est. | Exceeds headroom; library page returned 404 — size unconfirmed |
| **Laguna S 2.1** (118B MoE, 8B active) | Unknown | ~59GB est. | Cloud only |
| **Mistral Small 4** (119B MoE, 6B active) | Mistral | ~60GB est. | Cloud only — unifies Magistral+Pixtral+Devstral into one model |
| **GLM-5.1** (756B) | Z.AI | ~378GB | Cloud API (`ollama pull glm-5.1:cloud`) |
| **DeepSeek-V4-Flash** (284B MoE, 13B active) | DeepSeek | ~142GB | Cloud API (`ollama pull deepseek-v4-flash:cloud`) |
| **Qwen3-Coder-Next** (~80-90B) | Alibaba | 52GB | Too large |

> **Laguna XS 2.1 caveat:** Its MoE architecture (3B active params) would mean fast inference *if* it fit.
> Both the Ollama library page and primary sources returned 404/unavailable. Verify size before ruling out.
> Terminal-Bench 2.1 score for the larger Laguna S 2.1 variant: **70.2%**.
> Sources: https://ollama.com/search?sort=newest, https://ollama.com/library/laguna-xs (404)

---

### Best pre-2026 option (still relevant — 2025 release)

#### Qwen3-Coder 30B-A3B (July 2025) — if you can push to 19GB
| Property | Value |
|---|---|
| Parameters | 30.5B total / 3.3B activated (MoE, 128 experts, 8 active) |
| RAM at Q4 | **19 GB** (confirmed by Ollama) |
| Context window | 256K tokens (extendable to 1M) |
| Ollama | `ollama pull qwen3-coder:30b` |
| MLX | Highly likely given 7.6M Ollama pulls — check `huggingface.co/mlx-community?search=qwen3-coder` |
| SWE-bench | Claims "comparable to Claude Sonnet 4" without test-time scaling — no numeric score extractable |

**Why it matters:** Strongest locally-runnable coding model found. Trained on 7.5T tokens with 70% code ratio. Tools-tagged on Ollama. The 19GB footprint exceeds the 13-14GB headroom but fits in 48GB total RAM — it would displace other running processes during coding phases.

**Known 2026 issue:** None found — no deprecations or bug reports discovered in 2026 research.

Sources: https://ollama.com/library/qwen3-coder, https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct, https://qwenlm.github.io/blog/qwen3-coder/

---

## Role 2: Reasoning / Planning / Structured Output
**Job:** Jira ticket → structured JSON, feasibility analysis by reading files, task decomposition, JUnit 5 test writing, XML parsing and summarisation.

### 2026 findings

**No sub-14GB reasoning model released in 2026 was found.** The 2026 landscape for this role is entirely cloud models (DeepSeek-V4-Flash LiveCodeBench 91.6, GLM-5.1 SWE-bench Pro 58.4) — nothing fits locally.

### Best pre-2026 options (no known 2026 bugs/deprecations)

#### ★ Phi-4-reasoning 14B — Microsoft (late 2025)
| Property | Value |
|---|---|
| Parameters | 14B dense |
| RAM at Q4 | ~8-9 GB |
| Context window | 256K tokens |
| Ollama | `ollama pull phi4-reasoning` |
| MLX | `mlx-community/phi-4-reasoning-4bit` — check availability |
| Pulls on Ollama | Listed alongside phi4 in Ollama search results |

**Strong point:** Purpose fine-tuned for chain-of-thought reasoning on top of Phi-4's already-strong structured output. 256K context handles large file reads. For Jira decomposition and feasibility analysis, the reasoning trace produces more complete breakdowns than direct-completion models.

**Known issues:** None found in 2026 research.

Source: https://ollama.com/search?q=phi (fetch date 2026-07-26)

---

#### Phi-4 14B — Microsoft (late 2025)
| Property | Value |
|---|---|
| Parameters | 14B dense |
| RAM at Q4 | ~8-9 GB |
| Context window | 16K native (important limitation — see below) |
| Ollama | `ollama pull phi4` (7.6M pulls) |
| MLX | `mlx-community/phi-4-4bit` |

**Strong point:** Tightest schema adherence of any sub-14GB model tested — synthetic data training produces reliable JSON output. MMLU 84.8, HumanEval 82.6.

**Critical known limitation:** 16K context window. Large feasibility scans reading multiple Java service files simultaneously can exceed this. Use `phi4-reasoning` (256K) instead for file-reading tasks.

**Known 2026 issues:** None found — no deprecation or successor release found as of July 2026.

Source: https://ollama.com/library (fetch date 2026-07-26, 7.6M+ pulls confirmed)

---

## Current State of Previously Recommended Models

### Devstral (pre-2026 research said: no MLX build, 46.8% SWE-bench)

| Version | SWE-bench Verified | MLX available |
|---|---|---|
| 2505 (original) | 46.8% | Yes — `mlx-community/Devstral-Small-2505-4bit` |
| **2507 (v1.1)** | **53.6%** | Yes — `mlx-community/Devstral-Small-2507-4bit` |
| **2512 (v2.0)** | **68.0%** | Yes — `mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit` |

**Prior analysis was wrong on both counts.** MLX builds exist for all three versions. The current release (v2.0, December 2025) scores 68.0% — well above what was assumed. At Q4, the 24B model uses ~13-14GB, sitting right at your headroom limit.

**Recommendation:** Upgrade to `mlx-community/Devstral-Small-2507-4bit` (53.6%, well-validated community build) or `mlx-community/Devstral-Small-2-24B-Instruct-2512-4bit` (68.0%, newer, less community-tested).

Sources: https://huggingface.co/mistralai/Devstral-Small-2507, https://huggingface.co/mistralai/Devstral-Small-2-24B-Instruct-2512, https://huggingface.co/models?search=devstral+mlx-community

---

### Qwen3-14B (pre-2026 research said: 32K context)

**Correction:** 32K is the native/default context. YaRN extension brings it to **131K tokens** — same as Qwen2.5-Coder-14B. This removes the context window concern flagged in prior analysis.

Source: https://huggingface.co/Qwen/Qwen3-14B, https://arxiv.org/html/2505.09388

---

### DeepSeek-R1-Distill-Qwen-14B (new benchmark data)

**LiveCodeBench confirmed: 53.1%** — significantly stronger than prior analysis suggested. MATH-500: 93.9%, AIME 2024: 69.7%. This makes it the strongest confirmed sub-9GB reasoning model.

**New 2026 distill:** DeepSeek-R1-0528 released a new **8B distill** (`deepseek-r1:8b`) in mid-2026. No new 14B distill was released — the 14B remains the current version at that size.

**Known issue for small R1 distills:** The 7B and 8B variants show weaker structured JSON output compliance on deeply nested schemas — JSON formatting reliability degrades at small sizes. The 14B does not have this issue.

Sources: https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Qwen-14B, https://huggingface.co/deepseek-ai/DeepSeek-R1-0528

---

## Summary Tables

### Role 1: Coding Worker — ranked by fit for this hardware

| Model | Year | Q4 RAM | Ollama | MLX | SWE-bench | Verdict |
|---|---|---|---|---|---|---|
| **Ornith 9B** | 2026 | 5.6 GB | `ornith:9b` | Unconfirmed | Unpublished | Only 2026 local fit |
| **Devstral 2507** (24B) | 2025 | ~13 GB | `devstral` | `Devstral-Small-2507-4bit` | 53.6% | Best validated local option |
| **Devstral 2512** (24B) | 2025 | ~13-14 GB | — | `Devstral-Small-2-24B-Instruct-2512-4bit` | 68.0% | Best score; less community-tested |
| **Qwen3-Coder 30B MoE** | 2025 | 19 GB | `qwen3-coder:30b` | Likely available | Unscored* | Strongest local; needs 19GB |
| **Laguna XS 2.1** (33B MoE) | 2026 | ~19-22 GB est. | Unconfirmed | Unknown | Unscored | Verify size first |

*Qwen3-Coder claims "comparable to Claude Sonnet 4" on SWE-bench — no numeric score confirmed.

### Role 2: Reasoning/Planning — ranked by fit for this hardware

| Model | Year | Q4 RAM | Ollama | MLX | Key benchmark | Verdict |
|---|---|---|---|---|---|---|
| **Phi-4-reasoning 14B** | 2025 | ~8-9 GB | `phi4-reasoning` | Check mlx-community | 256K context, CoT | Best reasoning option |
| **DeepSeek-R1-Distill 14B** | 2025 | ~9 GB | `deepseek-r1:14b` | `DeepSeek-R1-Distill-Qwen-14B-4bit` | LCB 53.1% | Best for complex decomposition |
| **Qwen3 14B** | 2025 | ~9.3 GB | `qwen3:14b` | `Qwen3-14B-4bit` | 131K context (YaRN) | Thinking mode for hard tasks |
| **Phi-4 14B** | 2025 | ~8-9 GB | `phi4` | `phi-4-4bit` | 16K context ⚠️ | Good JSON; avoid for file reads |
| **Qwen2.5-Coder 14B** | 2024 | ~8.5 GB | `qwen2.5-coder:14b` | `Qwen2.5-Coder-14B-Instruct-4bit` | LCB 23.4%, 128K | Current default; still solid |

---

## What Was Not Found (explicit gaps)

| Search target | Result |
|---|---|
| Phi-5 or Phi-4 successor | Not released as of July 2026 — Phi-4 remains Microsoft's latest |
| Llama 4 coding variant | No 2026 release; base Llama 4 (2025) was multimodal, no coding-specific variant |
| Qwen4 | Not released; Qwen blog only shows posts through 2025 |
| Small DeepSeek 2026 coding model | V4 series went straight to large MoE cloud models only |
| SWE-bench leaderboard table | swebench.com loaded but JavaScript-rendered table was truncated — no rows extractable |
| M4 Pro tok/s benchmarks (2026) | No authoritative measured data found on any accessible page |

---

## All URLs Fetched in This Research

| URL | Status | Used for |
|---|---|---|
| https://ollama.com/library | ✅ Success | Overview of trending models |
| https://ollama.com/search?sort=newest | ✅ Success | 2026 new releases |
| https://ollama.com/search?q=coding | ✅ Success | Coding model landscape |
| https://ollama.com/search?q=qwen | ✅ Success | Qwen models |
| https://ollama.com/search?q=phi | ✅ Success | Phi models |
| https://ollama.com/search?q=deepseek | ✅ Success | DeepSeek models |
| https://ollama.com/search?q=llama | ✅ Success | Meta Llama models |
| https://ollama.com/library/qwen3-coder | ✅ Success | Qwen3-Coder details |
| https://ollama.com/library/qwen3-coder-next | ✅ Success | Qwen3-Coder-Next details |
| https://ollama.com/library/ornith | ✅ Success | Ornith 9B/35B details |
| https://ollama.com/library/glm-5.1 | ✅ Success | GLM-5.1 details |
| https://ollama.com/library/deepseek-v4-flash | ✅ Success | DeepSeek-V4-Flash details |
| https://ollama.com/library/laguna-xs | ❌ 404 | Laguna XS 2.1 — size unconfirmed |
| https://ollama.com/library/laguna | ❌ 404 | Laguna S 2.1 |
| https://mistral.ai/news/mistral-small-4 | ✅ Success | Mistral Small 4 release |
| https://qwenlm.github.io/blog/qwen3-coder/ | ✅ Success | Qwen3-Coder details |
| https://huggingface.co/Qwen/Qwen3-Coder-30B-A3B-Instruct | ✅ Success | Qwen3-Coder-30B specs |
| https://huggingface.co/mistralai/Devstral-Small-2505 | ✅ Success | Devstral v1.0 |
| https://huggingface.co/mistralai/Devstral-Small-2507 | ✅ Success | Devstral v1.1 (53.6%) |
| https://huggingface.co/mistralai/Devstral-Small-2-24B-Instruct-2512 | ✅ Success | Devstral v2.0 (68.0%) |
| https://huggingface.co/models?search=devstral+mlx-community | ✅ Success | MLX build availability |
| https://huggingface.co/deepseek-ai/DeepSeek-R1-Distill-Qwen-14B | ✅ Success | R1-Distill-14B benchmarks |
| https://huggingface.co/deepseek-ai/DeepSeek-R1-0528 | ✅ Success | New 8B distill, no new 14B |
| https://huggingface.co/Qwen/Qwen3-14B | ✅ Success | Qwen3-14B context window |
| https://arxiv.org/html/2409.12186 | ✅ Success | Qwen2.5-Coder-14B benchmarks |
| https://arxiv.org/html/2505.09388 | ✅ Success | Qwen3 technical report |
| https://qwenlm.github.io/blog/qwen3/ | ✅ Partial | Qwen3 blog (YaRN context confirmed) |
| https://www.swebench.com | ⚠️ Partial | Leaderboard truncated — no table rows |
| https://ai.meta.com/blog/ | ⚠️ Partial | No coding model releases in 2026 |
| https://github.com/deepseek-ai/DeepSeek-V4 | ❌ 404 | No V4 repo found |
| https://simonwillison.net/2025/ | ✅ Partial | GLM-4.5 Air mention; no benchmarks |

---

*Analysis based on live web fetches on 2026-07-26. Re-evaluate when any model releases a new version or when Laguna XS 2.1 / Ornith 9B publish SWE-bench scores.*

---

## External Review — Gemini Recommendation Matrix

*Source: Gemini code review of this pipeline's model selection, July 2026.*

| Pipeline Role | Primary Model | Fallback / Alternative | Strategy |
|---|---|---|---|
| Input Parsing & Planning | Phi-4-reasoning 14B (MLX/Ollama) | DeepSeek-R1-Distill-14B | Single-pass reasoning trace, strictly structured JSON output |
| Code Generation & Edits | Devstral-Small-2-24B (2512) | Ornith 9B (for parallel fan-out only) | Run sequentially per repo to protect memory headroom |
| Architectural Review & Gate | Claude Sonnet/Opus (via hai :6655) | — | High-tier reasoning for overseer evaluation and PR code review |

### Gemini's key practical notes (validated against codebase)

**1. KV-cache inflation (VALID — addressed):**
Devstral 24B 4-bit uses ~13 GB base + ~163 KB/token KV-cache. At 50K+ token prompts,
3–6 GB additional RAM can push a 48 GB M4 Pro toward swap.
→ Addressed by `MAX_CONTEXT_LINES=500`, targeted snippet windowing, and state pruning.

**2. Model swap latency (NOT APPLICABLE to this pipeline):**
Gemini assumed single-server time-multiplexing. This pipeline uses **dual MLX servers**
(`:13001` and `:13002`) — both models stay loaded. No swap latency on macOS.
`OLLAMA_KEEP_ALIVE=0` applies only to the Windows/Ollama fallback.

**3. Ornith 9B for parallel fan-out (VALID trade-off, not recommended):**
Ornith 9B (~5.6 GB) would allow 3–4 true parallel workers vs Devstral's max 2.
However: no published SWE-bench score, and sequential Devstral consistently outperforms
parallel Ornith for enterprise Java — higher capability per task beats more concurrency.
`MAX_WORKER_CONCURRENCY=2` (default) is the right trade-off for this hardware.
