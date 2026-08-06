# Approval UX Improvements — Work Plan

> **Branch:** `modularVanillaUI`  
> **Created:** 2026-08-06  
> **Status:** ✅ Implemented (2026-08-06)  
> **Priority:** Medium  
> **Effort:** ~0.5 day

---

## Issue 1: Question Answers Not Included in Re-plan Feedback

### Problem

At the **Plan Approval** gate, when the user:
1. Answers clarifying questions (e.g., "Where should the file be created?")
2. Also writes feedback in the text box (e.g., "Focus only on the backend module")
3. Clicks **"🔄 Re-plan with Feedback"**

Only the feedback text is sent to the task_planner for re-planning. The question answers
are **discarded** — they're only used when clicking "Approve Plan" (to fix uncertain paths).

### Expected Behavior

When clicking "Re-plan with Feedback" with both questions answered AND feedback text:
- The re-plan prompt should include BOTH the question answers AND the feedback text
- The task_planner should see: "User answered: Q1=X, Q2=Y. Additional feedback: ..."

### Current Code Flow

**UI (`ui/app.js` → `replanPipeline()`):**
```javascript
async function replanPipeline(pid) {
  const el = document.getElementById(`plan-feedback-${pid}`);
  const { text: fb, refs } = el ? _atMention.read(el) : { text: '', refs: [] };
  // ❌ Does NOT include _questionAnswers[pid]
  await fetch(`${API}/pipeline/${pid}/replan`, {
    method: 'POST',
    body: JSON.stringify({feedback: fb, refs}),
  });
}
```

**Backend (`main.py` → `/pipeline/{pid}/replan`):**
```python
# Sets plan_feedback in state → task_planner reads it
p["state"]["plan_feedback"] = req.feedback
```

**Task Planner (`src/agents/planning/task_planner.py`):**
```python
plan_feedback = state.get("plan_feedback", "")
# Uses plan_feedback in prompt — but never sees question answers
```

### Fix

**Step 1 — UI: Include question answers in replan request:**
```javascript
async function replanPipeline(pid) {
  const el = document.getElementById(`plan-feedback-${pid}`);
  const { text: fb, refs } = el ? _atMention.read(el) : { text: '', refs: [] };
  
  // Include answered questions as structured context
  const answers = _questionAnswers[pid] || {};
  const cleanAnswers = Object.fromEntries(
    Object.entries(answers).filter(([,v]) => v !== '__skip__')
  );
  
  // Prepend question answers to feedback text
  let fullFeedback = fb;
  if (Object.keys(cleanAnswers).length > 0) {
    const tab = state.tabs.find(t => t.id === pid);
    const questions = tab?.planQuestions || [];
    const qaText = questions
      .filter(q => cleanAnswers[q.id])
      .map(q => `Q: ${q.question}\nA: ${cleanAnswers[q.id]}`)
      .join('\n\n');
    fullFeedback = qaText + (fb ? `\n\nAdditional feedback:\n${fb}` : '');
  }
  
  await fetch(`${API}/pipeline/${pid}/replan`, {
    method: 'POST',
    body: JSON.stringify({feedback: fullFeedback, refs}),
  });
}
```

**Step 2 — No backend changes needed** — `plan_feedback` already flows to task_planner.

### Test

1. Start pipeline → reach plan approval
2. Answer a clarifying question
3. Type feedback in the text box
4. Click "Re-plan with Feedback"
5. Verify: the new plan reflects BOTH the question answer AND the feedback

---

## Issue 2: Intelligent File Placement — Improve `_suggest_paths()`

### Problem

When the task_planner LLM outputs `files_to_create: ["UNKNOWN:PIR design document"]`,
the system tries to suggest where to create the file. Currently `_suggest_paths()` does
a basic scan for files with matching extension, but:

1. Only looks at the first 20 files found
2. Doesn't consider the project's directory conventions (e.g., `docs/design/` for design docs)
3. Doesn't use the file description to infer the best location
4. Doesn't consider existing similar files (e.g., if there's already `docs/design/uom-design.md`)

### Current Implementation

```python
# src/agents/planning/task_planner.py
def _suggest_paths(repo: str, desc: str, state: dict) -> list[str]:
    repo_path = LOCAL_DEV_REPOS.get(repo)
    ext = ".md" if any(w in desc.lower() for w in ("doc", "report", "design")) else ".java"
    candidates = list_files_in_dir(repo_path, extension=ext, max_files=20)
    # Takes parent dirs of first 2 unique candidates
    ...
```

### Improved Implementation

```python
def _suggest_paths(repo: str, desc: str, state: dict) -> list[str]:
    """Suggest file paths based on project conventions and description."""
    from tools.filesystem_tools import list_files_in_dir
    repo_path = LOCAL_DEV_REPOS.get(repo)
    if not repo_path or not repo_path.exists():
        return []
    
    # Determine file type from description
    desc_lower = desc.lower()
    if any(w in desc_lower for w in ("doc", "report", "design", "analysis", "readme")):
        ext = ".md"
        # Look for existing docs directories
        doc_dirs = [d for d in repo_path.rglob("*") if d.is_dir() and 
                    d.name in ("docs", "doc", "documentation", "design")]
        if doc_dirs:
            # Use the most specific matching directory
            best_dir = sorted(doc_dirs, key=lambda d: len(d.parts), reverse=True)[0]
            name = _slugify(desc) + ext
            return [str(best_dir.relative_to(repo_path) / name)]
    elif any(w in desc_lower for w in ("test", "spec", "unit")):
        ext = ".java"
        # Look in test directories
        test_dirs = list(repo_path.rglob("src/test/java"))
        if test_dirs:
            name = _pascal_case(desc) + "Test.java"
            return [str(test_dirs[0].relative_to(repo_path) / name)]
    else:
        ext = ".java"
    
    # Fallback: find similar existing files and suggest sibling paths
    candidates = list_files_in_dir(repo_path, extension=ext, max_files=50)
    # Score candidates by description keyword overlap
    scored = []
    keywords = set(desc_lower.split())
    for c in candidates:
        path_words = set(c.lower().replace("/", " ").replace("_", " ").replace("-", " ").split())
        overlap = len(keywords & path_words)
        scored.append((overlap, c))
    scored.sort(reverse=True)
    
    # Take parent dir of best-matching file, suggest new file there
    suggestions = []
    seen_dirs = set()
    for _, c in scored[:5]:
        parent = str(Path(c).parent)
        if parent not in seen_dirs:
            seen_dirs.add(parent)
            name = _slugify(desc) + ext
            suggestions.append(f"{parent}/{name}")
        if len(suggestions) >= 2:
            break
    
    return suggestions


def _slugify(text: str) -> str:
    """Convert description to a filename-safe slug."""
    import re
    slug = re.sub(r'[^a-z0-9]+', '-', text.lower().strip())
    return slug.strip('-')[:40]


def _pascal_case(text: str) -> str:
    """Convert description to PascalCase for Java class names."""
    words = text.replace('-', ' ').replace('_', ' ').split()
    return ''.join(w.capitalize() for w in words[:4])
```

### Additional Enhancement: Use `repo_stacks` (TD-007)

When TD-007 is implemented, `_suggest_paths()` can use the detected stack to make
even better suggestions:
- Java project → suggest under `srv/src/main/java/...`
- Node.js project → suggest under `src/` or `lib/`
- Python project → suggest under `src/` or package directory
- Documentation → suggest under `docs/` if it exists

### Files to Change

| File | Change |
|------|--------|
| `ui/app.js` → `replanPipeline()` | Include question answers in feedback |
| `src/agents/planning/task_planner.py` → `_suggest_paths()` | Improved path suggestion logic |

### Test Cases

**Issue 1 test:**
- Mock: plan with questions + user provides answers + feedback
- Assert: re-plan prompt contains both Q&A text and feedback

**Issue 2 test:**
- Mock: repo with `docs/design/existing-doc.md`
- Call: `_suggest_paths("repo", "PIR design document", state)`
- Assert: suggests `docs/design/pir-design-document.md`

---

## Issue 3: Requirements Approval — Same Gap (Question Answers Lost on Feedback)

### Problem

The **Requirements Approval** gate has the identical UX gap as Issue 1:

1. User answers clarifying questions (e.g., "Should this produce code changes or documentation?")
2. User also types feedback in the text box (e.g., "Focus on the events module only")
3. Clicks **"Send Feedback & Re-Parse"**

Only the feedback text is sent to the parser for re-parsing. The question answers are
**discarded** — they're only used when clicking "Approve Requirements" (packaged into
`approval_feedback` as structured Q&A text).

### Current Code Flow

**UI (`ui/app.js` → `sendFeedback()`):**
```javascript
async function sendFeedback(pid) {
  const el = document.getElementById(`feedback-${pid}`);
  const { text: fb, refs } = el ? _atMention.read(el) : { text: '', refs: [] };
  // ❌ Does NOT include _questionAnswers[pid]
  await fetch(`${API}/pipeline/${pid}/feedback`, {
    method: 'POST',
    body: JSON.stringify({feedback: fb, refs}),
  });
}
```

**Backend (`main.py` → `/pipeline/{pid}/feedback`):**
```python
p["state"]["approval_feedback"] = req.feedback
p["state"]["requirements_approved"] = False  # triggers re-parse
```

**Parser agents** (`jira_parser.py`, `plain_text_input.py`):
```python
approval_feedback = state.get("approval_feedback", "")
# Uses approval_feedback in prompt — but only sees the text box content
```

### Expected Behavior

When clicking "Send Feedback & Re-Parse" with both questions answered AND feedback text:
- The re-parse prompt should include BOTH the question answers AND the feedback text
- The parser should see: "User answered: Q1=X, Q2=Y. Additional corrections: ..."

### Fix

**UI: Include question answers in feedback request:**
```javascript
async function sendFeedback(pid) {
  const el = document.getElementById(`feedback-${pid}`);
  const { text: fb, refs } = el ? _atMention.read(el) : { text: '', refs: [] };
  
  // Include answered questions as structured context
  const answers = _questionAnswers[pid] || {};
  const cleanAnswers = Object.fromEntries(
    Object.entries(answers).filter(([,v]) => v !== '__skip__')
  );
  
  // Prepend question answers to feedback text
  let fullFeedback = fb;
  if (Object.keys(cleanAnswers).length > 0) {
    const tab = state.tabs.find(t => t.id === pid);
    const questions = tab?.requirementsQuestions || [];
    const qaText = questions
      .filter(q => cleanAnswers[q.id])
      .map(q => `Q: ${q.question}\nA: ${cleanAnswers[q.id]}`)
      .join('\n\n');
    fullFeedback = qaText + (fb ? `\n\nAdditional feedback:\n${fb}` : '');
  }
  
  await fetch(`${API}/pipeline/${pid}/feedback`, {
    method: 'POST',
    body: JSON.stringify({feedback: fullFeedback, refs}),
  });
}
```

**No backend changes needed** — `approval_feedback` already flows to both parsers
(jira_parser and plain_text_input both read it and inject into their prompts).

### Note: Approve Button Already Works Correctly

The "Approve Requirements" button (`approvePipeline()`) already handles this correctly:
```javascript
// In approvePipeline():
const cleanAnswers = Object.fromEntries(
  Object.entries(answers).filter(([,v]) => v !== '__skip__')
);
await fetch(`${API}/pipeline/${pid}/approve`, {
  body: JSON.stringify({answers: cleanAnswers}),
});
```

The backend's `/pipeline/{pid}/approve` endpoint packages answers into `approval_feedback`:
```python
if req.answers:
    answered = [f"Q: {q['question']}\nA: {req.answers[q['id']]}" for q in questions if q["id"] in req.answers]
    p["state"]["approval_feedback"] = "\n\n".join(answered)
```

So the gap is ONLY in the "Send Feedback" path — not the "Approve" path.

### Files to Change

| File | Change |
|------|--------|
| `ui/app.js` → `sendFeedback()` | Include question answers in feedback text |

### Test

1. Start pipeline → reach requirements approval with clarifying questions
2. Answer a question
3. Type additional feedback in the text box
4. Click "Send Feedback & Re-Parse"
5. Verify: the re-parsed result reflects BOTH the question answer AND the feedback

---

---

## Issue 4: Per-File Write Approval Gate (FileHandler Agent)

### Problem

The CodeWorker agent previously wrote files directly to disk without any user confirmation.
Users had no opportunity to review generated code before it was committed to the worktree.

### Solution: FileHandlerAgent

A new `FileHandlerAgent` sits between CodeWorker and checkstyle. It:
1. Pauses the pipeline after code generation
2. Shows each file to the user with: path, action (create/modify), content preview
3. User decides per file: ✓ Approve | ✗ Skip | 💬 Feedback
4. Files with feedback are sent back to CodeWorker for targeted rework (max 3 loops)
5. Approved files are written to disk; skipped files are discarded

### Files Changed

| File | Change |
|------|--------|
| `src/agents/execution/file_handler.py` | **NEW** — FileHandlerAgent + decide() router |
| `pipeline/agents/file_handler.py` | **NEW** — thin shim |
| `src/agents/__init__.py` | Register FileHandlerAgent |
| `src/core/state.py` | Add `pending_writes`, `file_write_iteration` |
| `src/agents/execution/code_worker.py` | Stop writing to disk; return `pending_writes`; add rework mode |
| `graph.yaml` | Add file_handler node; rewire code_worker → file_handler → checkstyle |
| `src/core/graph_loader.py` | Add file_handler to `interrupt_before` |
| `src/server/routes/pipeline.py` | Add `/approve-writes` endpoint + SSE signal |
| `src/server/models.py` | Add `FileDecision`, `FileApprovalRequest` |
| `ui/app.js` | File approval panel + SSE handler |
| `src/agents/audit/code_reviewer.py` | Enhanced with `pending_writes` context (exact paths + content) |
| `tests/test_structural.py` | Updated expected agent count (18) + file_handler in all checks |

### Flow

```
CodeWorker (generates content → pending_writes)
  → file_handler (interrupt_before — pauses for user)
    → User: ✓ Approve / ✗ Skip / 💬 Feedback per file
      → If feedback: route back to code_worker (rework mode, max 3 loops)
      → If all decided: write approved files → checkstyle_after_code
```

---

*Created: 2026-08-06 03:17 IST (updated 03:48 IST)*
