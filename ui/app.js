/* Agent Pipeline UI v2 — multi-tab, dual input mode, approval panels, session history, settings, theming */

const API = window.location.origin;
let inputMode = 'jira';
let historyOffset = 0;
const HISTORY_PAGE = 20;
let _historySearchTerm = '';
let _historySearchTimer = null;

// ── Theme ─────────────────────────────────────────────────────────────────────
const THEMES = ['dark', 'light', 'system'];
const THEME_ICONS = { dark: '🌙', light: '☀️', system: '💻' };
let _theme = localStorage.getItem('theme') || 'dark';

function applyTheme(t) {
  _theme = t;
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('theme', t);
  const btn = document.getElementById('btn-theme');
  if (btn) btn.textContent = THEME_ICONS[t];
  btn.title = `Theme: ${t} — click to cycle`;
}

function cycleTheme() {
  const idx = (THEMES.indexOf(_theme) + 1) % THEMES.length;
  applyTheme(THEMES[idx]);
}

// ── Config / setup gate ───────────────────────────────────────────────────────
let _configCache = null;

async function loadConfig() {
  try {
    const res = await fetch(`${API}/config`);
    if (!res.ok) return;
    _configCache = await res.json();
    renderCodepathPill(_configCache);
    if (!_configCache.is_set) showSetupGate();
    else hideSetupGate();
  } catch {
    // Server not reachable yet — show pill in loading state
  }
}

function renderCodepathPill(cfg) {
  const pill = document.getElementById('codepath-pill');
  const text = document.getElementById('codepath-text');
  const repos = document.getElementById('codepath-repos');
  const btn = document.getElementById('btn-new');

  if (!cfg || !cfg.is_set) {
    pill.className = 'codepath-pill unset';
    text.textContent = 'not configured — click to set';
    repos.textContent = '';
    btn.disabled = true;
    btn.title = 'Set your coding folder first';
  } else {
    pill.className = 'codepath-pill';
    // Show last 2 path segments to keep it compact
    const parts = cfg.local_dev_code_base.replace(/^~/, '~').split('/');
    text.textContent = parts.length > 2 ? '…/' + parts.slice(-2).join('/') : cfg.local_dev_code_base;
    pill.title = cfg.local_dev_code_base;
    const n = cfg.repos_found.length;
    const total = n + (cfg.repos_missing || []).length;
    repos.textContent = `${n}/${total} repos`;
    btn.disabled = false;
    btn.title = '';
  }
}

// ── Setup gate ────────────────────────────────────────────────────────────────
function showSetupGate() {
  document.getElementById('setup-gate').classList.remove('hidden');
  document.getElementById('gate-codepath').focus();
}
function hideSetupGate() {
  document.getElementById('setup-gate').classList.add('hidden');
}

async function onGatePathInput() {
  const val = document.getElementById('gate-codepath').value.trim();
  const hint = document.getElementById('gate-hint');
  if (!val) { hint.className = 'setup-gate-hint'; hint.textContent = 'Enter the folder containing your repos as subfolders.'; return; }
  hint.className = 'setup-gate-hint'; hint.textContent = 'Checking...';
  // Optimistic: just show the path — server validates on save
}

async function saveGatePath() {
  const val = document.getElementById('gate-codepath').value.trim();
  if (!val) return;
  const hint = document.getElementById('gate-hint');
  try {
    const res = await fetch(`${API}/config`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({local_dev_code_base: val}),
    });
    if (!res.ok) { hint.className = 'setup-gate-hint err'; hint.textContent = `Error: ${await res.text()}`; return; }
    const data = await res.json();
    _configCache = {...(_configCache || {}), ...data, is_set: true};
    renderCodepathPill(_configCache);
    if (!data.path_exists) {
      hint.className = 'setup-gate-hint err';
      hint.textContent = `⚠ Path does not exist: ${data.expanded}. Check the path and try again.`;
      return;
    }
    hideSetupGate();
    hint.className = 'setup-gate-hint ok';
    hint.textContent = `✓ Saved — ${data.repos_found.length} repos found`;
  } catch (e) { hint.className = 'setup-gate-hint err'; hint.textContent = `Failed: ${e.message}`; }
}

document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && !document.getElementById('setup-gate').classList.contains('hidden')) {
    saveGatePath();
  }
});

// ── Settings panel ────────────────────────────────────────────────────────────
let settingsOpen = false;
let historyOpen = false;

function openSettings() {
  if (settingsOpen) {
    settingsOpen = false;
    document.getElementById('settings-panel').classList.remove('open');
    return;
  }
  settingsOpen = true;
  document.getElementById('settings-panel').classList.add('open');
  if (_configCache) {
    document.getElementById('settings-codepath').value = _configCache.local_dev_code_base || '';
    renderSettingsRepos(_configCache);
  }
  // Close other panels
  document.getElementById('history-panel').classList.remove('open');
  historyOpen = false;
  document.getElementById('mcp-panel').classList.remove('open');
  mcpPanelOpen = false;
  _appconfigOpen = false;
  document.getElementById('appconfig-panel').classList.remove('open');
}

function closeSettings() {
  settingsOpen = false;
  document.getElementById('settings-panel').classList.remove('open');
}

function renderSettingsRepos(cfg) {
  const container = document.getElementById('settings-repos');
  container.innerHTML = '<div style="font-size:11px;color:var(--text-dim)">Loading repos...</div>';
  // Load from /repos endpoint which has full active state
  fetch(`${API}/repos`).then(r => r.json()).then(repos => {
    if (!repos.length) {
      container.innerHTML = '<div style="font-size:11px;color:var(--text-dim)">No repos configured.</div>';
      return;
    }
    container.innerHTML = repos.map(r => `
      <div style="display:flex;flex-direction:column;gap:2px;padding:7px 0;border-bottom:1px solid var(--border)">
        <div style="display:flex;align-items:center;gap:8px">
          <span style="font-size:11px;font-weight:600;color:${r.exists?'var(--text)':'var(--text-dim)'};flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
            title="${esc(r.name)}">${esc(r.name)}</span>
          <span style="font-size:9px;color:${r.exists?'var(--success)':'var(--error)'};flex-shrink:0">${r.exists?'✓ found':'✗ missing'}</span>
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;flex-shrink:0">
            <input type="checkbox" ${r.active?'checked':''} onchange="toggleRepo('${esc(r.name)}',this.checked)"
              style="accent-color:var(--success);width:14px;height:14px" />
            <span style="font-size:10px;color:${r.active?'var(--success)':'var(--text-dim)'}">${r.active?'Active':'Inactive'}</span>
          </label>
          <button onclick="removeRepo('${esc(r.name)}')"
            style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:14px;line-height:1;padding:0 2px"
            title="Remove repo">&times;</button>
        </div>
        <div style="font-size:10px;color:var(--text-dim);font-family:var(--font-mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
          title="${esc(r.path)}">${esc(r.path)}</div>
      </div>`).join('') + `
    <div style="display:flex;gap:6px;margin-top:10px;align-items:center">
      <input type="text" id="add-repo-path" placeholder="/path/to/my-repo"
        style="flex:1;background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:11px;font-family:var(--font-mono)"
        onkeydown="if(event.key==='Enter')addRepo()" />
      <button onclick="addRepo()"
        style="background:var(--accent);color:#fff;border:none;border-radius:5px;padding:5px 10px;cursor:pointer;font-size:11px;white-space:nowrap">+ Add</button>
    </div>`;
  }).catch(() => {
    container.innerHTML = '<div style="font-size:11px;color:var(--error)">Failed to load repos</div>';
  });
}

async function addRepo() {
  const inp = document.getElementById('add-repo-path');
  if (!inp) return;
  const path = inp.value.trim();
  if (!path) return;
  try {
    const res = await fetch(`${API}/repos`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'add', path}),
    });
    const data = await res.json();
    if (!res.ok) { alert(`Add failed: ${data.detail || JSON.stringify(data)}`); return; }
    inp.value = '';
    renderSettingsRepos(_configCache);
    loadConfig();  // refresh topbar pill
  } catch (e) { alert(`Add failed: ${e.message}`); }
}

async function removeRepo(name) {
  if (!confirm(`Remove "${name}" from the repo list?`)) return;
  try {
    const res = await fetch(`${API}/repos`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'remove', name}),
    });
    if (!res.ok) { const d=await res.json(); alert(`Remove failed: ${d.detail}`); return; }
    renderSettingsRepos(_configCache);
    loadConfig();
  } catch (e) { alert(`Remove failed: ${e.message}`); }
}

async function toggleRepo(name, active) {
  try {
    await fetch(`${API}/repos`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'toggle', name, active}),
    });
    renderSettingsRepos(_configCache);  // re-render to update label colour
  } catch (e) { alert(`Toggle failed: ${e.message}`); }
}

async function onSettingsPathInput() {
  const val = document.getElementById('settings-codepath').value.trim();
  const hint = document.getElementById('settings-path-hint');
  hint.className = 'field-hint';
  hint.textContent = val ? `Will be saved to .env as LOCAL_DEV_CODE_BASE=${val}` : 'Folder containing all your source repos as subfolders.';
}

async function saveSettings() {
  const val = document.getElementById('settings-codepath').value.trim();
  const hint = document.getElementById('settings-path-hint');
  if (!val) { hint.className = 'field-hint err'; hint.textContent = 'Path cannot be empty.'; return; }
  hint.className = 'field-hint'; hint.textContent = 'Saving...';
  try {
    const res = await fetch(`${API}/config`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({local_dev_code_base: val}),
    });
    if (!res.ok) { hint.className = 'field-hint err'; hint.textContent = `Error: ${await res.text()}`; return; }
    const data = await res.json();
    _configCache = {...(_configCache || {}), ...data, is_set: true};
    renderCodepathPill(_configCache);
    renderSettingsRepos(_configCache);
    if (!data.path_exists) {
      hint.className = 'field-hint err';
      hint.textContent = `⚠ Path does not exist: ${data.expanded}`;
    } else {
      hint.className = 'field-hint ok';
      hint.textContent = `✓ Saved — ${data.repos_found.length}/${data.repos_found.length + data.repos_missing.length} repos found`;
      document.getElementById('btn-new').disabled = false;
    }
  } catch (e) { hint.className = 'field-hint err'; hint.textContent = `Failed: ${e.message}`; }
}

  // Stages shown in the bar — merged parser handles both jira_parser and plain_text_input
  const STAGES = [
  {key: 'input_router',           label: 'Router',        keys: ['input_router']},
  {key: 'parser',                 label: 'Parser',        keys: ['jira_parser', 'plain_text_input']},
  {key: 'requirements_approval',  label: 'Req. Approval', keys: ['requirements_approval']},
  {key: 'feasibility_scanner',    label: 'Feasibility',   keys: ['feasibility_scanner']},
  {key: 'task_planner',           label: 'Planner',       keys: ['task_planner']},
  {key: 'planning_approval',      label: 'Plan Approval', keys: ['planning_approval']},
  {key: 'code_worker',            label: 'Workers',       keys: ['code_worker']},
  {key: 'checkstyle_after_code',  label: 'Style₁',        keys: ['checkstyle_after_code']},
  {key: 'test_agent',             label: 'Tests',         keys: ['test_agent']},
  {key: 'checkstyle_after_tests', label: 'Style₂',        keys: ['checkstyle_after_tests']},
  {key: 'overseer',               label: 'Overseer',      keys: ['overseer']},
  {key: 'coverage_checker',       label: 'Coverage',      keys: ['coverage_checker']},
  {key: 'code_reviewer',          label: 'Review',        keys: ['code_reviewer']},
  {key: 'review_implementer',     label: 'Apply',         keys: ['review_implementer']},
  {key: 'checkstyle_after_review',label: 'Style₃',        keys: ['checkstyle_after_review']},
  {key: 'final_gate',             label: 'Gate',          keys: ['final_gate']},
];

// ── App Config Panel ──────────────────────────────────────────────────────────
let _appconfigOpen = false;
let _appconfigTab = 'basic';
let _appconfigSchema = [];
let _appconfigEdits = {};
let _modelNames = {}; // fetched once from GET /models at config panel open

function toggleAppConfig() {
  _appconfigOpen = !_appconfigOpen;
  const panel = document.getElementById('appconfig-panel');
  panel.classList.toggle('open', _appconfigOpen);
  if (_appconfigOpen) {
    // Close other panels
    document.getElementById('history-panel').classList.remove('open');
    historyOpen = false;
    document.getElementById('settings-panel').classList.remove('open');
    settingsOpen = false;
    _appconfigEdits = {};
    loadAppConfig();
  }
}

function closeAppConfig() {
  _appconfigOpen = false;
  document.getElementById('appconfig-panel').classList.remove('open');
}

async function loadAppConfig() {
  document.getElementById('appconfig-fields').innerHTML =
    '<div style="font-size:11px;color:var(--text-dim);text-align:center;padding:24px">Loading...</div>';
  try {
    const [res, modelsRes] = await Promise.all([
      fetch(`${API}/app-config`),
      fetch(`${API}/models`),
    ]);
    if (!res.ok) throw new Error(await res.text());
    _appconfigSchema = await res.json();
    if (modelsRes.ok) _modelNames = await modelsRes.json();
    renderAppConfigFields();
  } catch (e) {
    document.getElementById('appconfig-fields').innerHTML =
      `<div style="color:var(--error);padding:16px;font-size:12px">Failed to load config: ${esc(e.message)}</div>`;
  }
}

function switchConfigTab(tab) {
  _appconfigTab = tab;
  ['basic', 'advanced', 'pro'].forEach(t => {
    const btn = document.getElementById(`stab-${t}`);
    if (!btn) return;
    const active = t === tab;
    btn.style.background = active ? 'var(--accent)' : 'var(--surface)';
    btn.style.color = active ? '#fff' : 'var(--text-dim)';
    btn.style.borderColor = active ? 'var(--accent)' : 'var(--border)';
    btn.style.fontWeight = active ? '600' : '500';
  });
  renderAppConfigFields();
  if (tab === 'advanced') setTimeout(loadGlobalContextPreview, 50);
}

function renderAppConfigFields() {
  const container = document.getElementById('appconfig-fields');

  // Pro tab — per-stage LLM selector
  if (_appconfigTab === 'pro') {
    const mn = _modelNames;
    const planningModel = mn['planning-llm'] || 'planning-llm';
    const codingModel   = mn['coding-llm']   || 'coding-llm';
    const expertModel   = mn['expert-llm']   || 'expert-llm';

    const STAGES = [
      { key: 'STAGE_LLM_PLANNER',  label: 'Planner',  note: '' },
      { key: 'STAGE_LLM_WORKER',   label: 'Worker',   note: '' },
      { key: 'STAGE_LLM_TESTER',   label: 'Tester',   note: '' },
      { key: 'STAGE_LLM_OVERSEER', label: 'Overseer', note: 'Expert skips quality threshold' },
      { key: 'STAGE_LLM_REVIEWER', label: 'Reviewer', note: 'Reviewer also fixes review comments' },
    ];

    const rows = STAGES.map(s => {
      const current = _appconfigEdits[s.key] !== undefined
        ? _appconfigEdits[s.key]
        : (_appconfigSchema.find(f => f.key === s.key)?.value || 'local');
      return `
        <div style="display:flex;align-items:center;gap:0;padding:8px 0;border-bottom:1px solid var(--border)">
          <div style="min-width:90px;font-size:12px;color:var(--text);font-weight:500">${s.label}</div>
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;min-width:90px;font-size:12px;color:var(--text-dim)">
            <input type="radio" name="pro-${s.key}" value="local" ${current==='local'?'checked':''}
              style="accent-color:var(--accent)"
              onchange="_appconfigEdits['${s.key}']='local';renderAppConfigFields()" />
            Local
          </label>
          <label style="display:flex;align-items:center;gap:6px;cursor:pointer;min-width:90px;font-size:12px;color:var(--text-dim)">
            <input type="radio" name="pro-${s.key}" value="expert" ${current==='expert'?'checked':''}
              style="accent-color:var(--accent)"
              onchange="_appconfigEdits['${s.key}']='expert';renderAppConfigFields()" />
            Expert
          </label>
          ${s.note ? `<span style="font-size:10px;color:var(--warn);margin-left:8px">⚠ ${esc(s.note)}</span>` : ''}
        </div>`;
    }).join('');

    container.innerHTML = `
      <div class="settings-field">
        <div style="font-size:13px;font-weight:600;color:var(--text);margin-bottom:6px">🧠 LLM Selection per Stage</div>
        <div class="field-hint" style="color:var(--warn);margin-bottom:10px">⚠ Using Expert (cloud) LLMs increases your billing via the hai proxy.</div>
        <div style="margin-bottom:12px;line-height:2">
          <span class="field-hint">Local Planning LLM &nbsp;—&nbsp;</span><code style="font-size:11px;color:var(--text)">${esc(planningModel)}</code><br/>
          <span class="field-hint">Local Coding LLM &nbsp;&nbsp;—&nbsp;</span><code style="font-size:11px;color:var(--text)">${esc(codingModel)}</code><br/>
          <span class="field-hint">Expert Cloud LLM &nbsp;&nbsp;—&nbsp;</span><code style="font-size:11px;color:var(--text)">${esc(expertModel)}</code>
        </div>
        <div style="border-top:1px solid var(--border);padding-top:10px">
          <div style="display:flex;padding-bottom:6px;border-bottom:1px solid var(--border)">
            <label style="min-width:90px;font-size:11px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:.4px">Stage</label>
            <label style="min-width:90px;font-size:11px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:.4px">Local</label>
            <label style="min-width:90px;font-size:11px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:.4px">Expert</label>
          </div>
          ${rows}
        </div>
      </div>`;
    return;
  }
  const fields = _appconfigSchema.filter(s => s.section === _appconfigTab);

  const html = fields.map(s => {
    const val = _appconfigEdits[s.key] !== undefined ? _appconfigEdits[s.key] : s.value;
    const envBadge = s.env_override
      ? `<span style="font-size:9px;background:rgba(56,189,248,.15);color:var(--info);border-radius:3px;padding:1px 5px;margin-left:4px">.env</span>`
      : '';

    let input;
    if (s.type === 'boolean') {
      input = `<select id="cfg-${s.key}" onchange="_appconfigEdits['${s.key}']=this.value"
                 style="width:100%;background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:6px 8px;color:var(--text);font-size:12px">
                 <option value="true" ${val==='true'?'selected':''}>true</option>
                 <option value="false" ${val!=='true'?'selected':''}>false</option>
               </select>`;
    } else if (s.type === 'select') {
      const opts = (s.options || []).map(o =>
        `<option value="${esc(o)}" ${val===o?'selected':''}>${esc(o)}</option>`).join('');
      input = `<select id="cfg-${s.key}" onchange="_appconfigEdits['${s.key}']=this.value"
                 style="width:100%;background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:6px 8px;color:var(--text);font-size:12px">
                 ${opts}
               </select>`;
    } else if (s.type === 'secret') {
      const fid = `cfg-${s.key}`;
      const tid = `tgl-${s.key}`;
      input = `<div style="display:flex;gap:6px;align-items:center">
        <input type="password" id="${fid}" value="${esc(val)}"
          oninput="_appconfigEdits['${s.key}']=this.value"
          style="flex:1;background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:6px 8px;color:var(--text);font-size:12px;font-family:var(--font-mono)" />
        <button id="${tid}" type="button" onclick="toggleSecretVisibility('${fid}','${tid}')"
          style="background:none;border:1px solid var(--border);border-radius:5px;padding:4px 8px;cursor:pointer;font-size:13px;color:var(--text-dim);flex-shrink:0"
          title="Show/hide">👁</button>
      </div>`;
    } else if (s.type === 'file') {
      // Special widget for global-context.md — upload / download / preview
      input = `<div style="display:flex;flex-direction:column;gap:6px">
        <div style="display:flex;gap:6px">
          <label style="flex:1">
            <input type="file" accept=".md,.txt" style="display:none"
              onchange="uploadGlobalContext(this)" />
            <span class="btn-cancel" style="cursor:pointer;display:block;text-align:center;padding:5px 10px;font-size:11px">
              ⬆ Upload global-context.md
            </span>
          </label>
          <button class="btn-cancel" onclick="downloadGlobalContext()"
            style="font-size:11px;padding:5px 10px">⬇ Download</button>
          <button class="btn-cancel" onclick="loadGlobalContextPreview()"
            style="font-size:11px;padding:5px 10px">👁 Preview</button>
        </div>
        <div id="global-context-preview"
          style="display:none;background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:8px;font-size:11px;font-family:var(--font-mono);color:var(--text-dim);max-height:160px;overflow-y:auto;white-space:pre-wrap"></div>
        <div style="font-size:10px;color:var(--text-dim)" id="global-context-path">path: loading...</div>
      </div>`;
    } else {
      input = `<input type="text" id="cfg-${s.key}" value="${esc(val)}"
                 oninput="_appconfigEdits['${s.key}']=this.value"
                 style="width:100%;background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:6px 8px;color:var(--text);font-size:12px;font-family:${s.type==='path'?'var(--font-mono)':'inherit'}" />`;
    }

    return `<div class="settings-field">
      <label style="display:flex;align-items:center">${esc(s.label)}${envBadge}</label>
      ${input}
      <div class="field-hint">${esc(s.description)}</div>
    </div>`;
  }).join('');

  container.innerHTML = html ||
    `<div style="color:var(--text-dim);padding:16px;font-size:12px">No settings in this section.</div>`;
}

function toggleSecretVisibility(inputId, btnId) {
  const inp = document.getElementById(inputId);
  const btn = document.getElementById(btnId);
  if (!inp) return;
  const isHidden = inp.type === 'password';
  inp.type = isHidden ? 'text' : 'password';
  if (btn) btn.textContent = isHidden ? '🙈' : '👁';
}

async function loadGlobalContextPreview() {
  try {
    const r = await fetch(`${API}/global-context`);
    const data = await r.json();
    const preview = document.getElementById('global-context-preview');
    const pathEl = document.getElementById('global-context-path');
    if (preview) {
      preview.textContent = data.content ? data.content.slice(0, 1000) + (data.content.length > 1000 ? '\n...' : '') : '(empty — no global-context.md yet)';
      preview.style.display = 'block';
    }
    if (pathEl) pathEl.textContent = `path: ${data.path}`;
  } catch (e) { alert(`Failed to load: ${e.message}`); }
}

async function uploadGlobalContext(input) {
  const file = input.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  try {
    const r = await fetch(`${API}/global-context/upload`, { method: 'POST', body: fd });
    const data = await r.json();
    if (!r.ok) { alert(`Upload failed: ${data.detail || JSON.stringify(data)}`); return; }
    alert(`Saved — ${data.chars} characters written to global-context.md`);
    loadGlobalContextPreview();
  } catch (e) { alert(`Upload failed: ${e.message}`); }
  input.value = '';
}

function downloadGlobalContext() {
  window.open(`${API}/global-context/download`, '_blank');
}

async function saveAppConfig() {
  if (Object.keys(_appconfigEdits).length === 0) { closeAppConfig(); return; }
  try {
    const res = await fetch(`${API}/app-config`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(_appconfigEdits),
    });
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();
    // Refresh schema with new values
    await loadAppConfig();
    // If LOCAL_DEV_CODE_BASE changed, refresh the codepath pill
    if (_appconfigEdits['LOCAL_DEV_CODE_BASE']) loadConfig();
    _appconfigEdits = {};
    // Brief success flash
    const btn = document.querySelector('#appconfig-panel .btn-save-settings');
    if (btn) { const orig=btn.textContent; btn.textContent='✓ Saved'; setTimeout(()=>btn.textContent=orig,2000); }
  } catch (e) {
    alert(`Save failed: ${e.message}`);
  }
}
const state = {
  tabs: [],        // [{id, label, inputMode, status, score, logEvents, activeStage, sse, ticketData, subtasks}]
  activeTab: null,
};

// ── Boot ──────────────────────────────────────────────────────────────────────
// ── System stats sparklines ───────────────────────────────────────────────────
const _cpuHistory = [];
const _memHistory = [];
const _STATS_MAX = 20;

function _statColor(pct) {
  if (pct > 85) return '#f97316';  // dark orange
  if (pct > 50) return '#f59e0b';  // yellow/amber
  return '#22c55e';                 // green
}

function _drawSparkline(canvasId, history, label) {
  const canvas = document.getElementById(canvasId);
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  const W = canvas.width, H = canvas.height;
  ctx.clearRect(0, 0, W, H);
  if (!history.length) return;

  const last = history[history.length - 1];
  const color = _statColor(last);
  const pad = 2;

  const pts = history.map((v, i) => ({
    x: pad + (i / (_STATS_MAX - 1)) * (W - pad * 2),
    y: H - pad - (v / 100) * (H - pad * 2),
  }));

  // Fill: start at first-point x on baseline, trace line, return to last-point x on baseline
  ctx.beginPath();
  ctx.moveTo(pts[0].x, H - pad);           // bottom-left anchor
  pts.forEach(p => ctx.lineTo(p.x, p.y));  // up along the data line
  ctx.lineTo(pts[pts.length - 1].x, H - pad); // back down to baseline
  ctx.closePath();
  ctx.fillStyle = color + '66';
  ctx.fill();

  // Stroke line on top
  ctx.beginPath();
  pts.forEach((p, i) => i === 0 ? ctx.moveTo(p.x, p.y) : ctx.lineTo(p.x, p.y));
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.5;
  ctx.stroke();

  // Label
  ctx.font = `bold 9px -apple-system,sans-serif`;
  ctx.fillStyle = color;
  ctx.textAlign = 'right';
  ctx.textBaseline = 'top';
  ctx.fillText(`${label} ${Math.round(last)}%`, W - pad, pad);
}

async function _pollSystemStats() {
  try {
    const r = await fetch(`${API}/system/stats`);
    const d = await r.json();
    _cpuHistory.push(d.cpu ?? 0);
    _memHistory.push(d.memory ?? 0);
    if (_cpuHistory.length > _STATS_MAX) _cpuHistory.shift();
    if (_memHistory.length > _STATS_MAX) _memHistory.shift();
    _drawSparkline('cpu-graph', _cpuHistory, 'CPU');
    _drawSparkline('mem-graph', _memHistory, 'MEM');
  } catch { /* server not ready yet — silent */ }
}

function _initSystemStats() {
  _pollSystemStats();
  setInterval(_pollSystemStats, 2000);
}

window.addEventListener('DOMContentLoaded', async () => {
  applyTheme(_theme);
  await loadConfig();
  _initSystemStats();
  // Populate MCP button count on load using last-known status from DB (no ping needed)
  fetch(`${API}/mcp-servers`).then(r => r.json()).then(servers => {
    _mcpServersCache = servers;
    // Pre-seed status cache from persisted last_status so UI shows correctly on reload
    servers.forEach(s => {
      if (s.last_status) {
        _mcpStatusCache[s.name] = {
          status: s.enabled === false && s.last_status !== 'live' ? 'disabled' : s.last_status,
          tools: s.last_tools || [],
          tool_count: (s.last_tools || []).length,
          error: '',
          last_checked: s.last_checked || '',
        };
      }
    });
    _updateMcpBtnCount();
  }).catch(() => {});

  const saved = JSON.parse(localStorage.getItem('pipeline_tabs') || '[]');
  for (const t of saved) addTab(t);

  for (const tab of state.tabs) {
    if (tab.status === 'running' || tab.status === 'starting') {
      subscribeToSSE(tab.id);
    } else {
      fetchPipelineDetail(tab.id);
    }
  }

  if (state.tabs.length > 0) setActiveTab(state.tabs[0].id);
  renderTabs();
  renderPanel();
});

// ── Modal ─────────────────────────────────────────────────────────────────────
function showModal() {
  if (!_configCache || !_configCache.is_set) { showSetupGate(); return; }
  document.getElementById('modal').classList.remove('hidden');
  document.getElementById(inputMode === 'jira' ? 'ticket-input' : 'text-input').focus();
  _initJiraStatus();
  renderGuidelinesList();
}
function hideModal() {
  document.getElementById('modal').classList.add('hidden');
  document.getElementById('ticket-input').value = '';
  _atMention.clear(document.getElementById('text-input'));
  _closeJiraDropdown();
  // Clear ticket preview
  const preview = document.getElementById('jira-ticket-preview');
  if (preview) { preview.classList.remove('visible'); }
  const content = document.getElementById('jira-ticket-content');
  if (content) content.style.display = 'none';
}
function switchInputMode(mode) {
  inputMode = mode;
  document.getElementById('tab-jira').classList.toggle('active', mode === 'jira');
  document.getElementById('tab-text').classList.toggle('active', mode === 'text');
  document.getElementById('input-jira').classList.toggle('hidden', mode !== 'jira');
  document.getElementById('input-text').classList.toggle('hidden', mode !== 'text');
}

// ── @-mention file picker ─────────────────────────────────────────────────────
// Works on any [data-at-input] contenteditable div.
// Typing @<non-space> triggers a file search dropdown from active repos.
// On select, inserts a styled .at-chip span. Plain @ chars are unaffected.

const _atMention = (() => {
  let _dd = null;           // dropdown element
  let _activeInput = null;  // element being typed into
  let _activeIdx = -1;      // keyboard nav index
  let _results = [];        // current search results
  let _timer = null;

  function _createDropdown() {
    const dd = document.createElement('div');
    dd.className = 'at-mention-dropdown';
    dd.style.display = 'none';
    document.body.appendChild(dd);
    return dd;
  }

  function _getDD() {
    if (!_dd || !document.body.contains(_dd)) _dd = _createDropdown();
    return _dd;
  }

  function _hide() {
    if (_dd) _dd.style.display = 'none';
    _activeIdx = -1;
    _results = [];
  }

  // Scan text nodes before the caret — return {node, offset, fragment} of current @<word>
  function _getAtFragment() {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return null;
    const range = sel.getRangeAt(0);
    const node = range.startContainer;
    if (node.nodeType !== Node.TEXT_NODE) return null;
    const text = node.textContent.slice(0, range.startOffset);
    // Find last @ that is either at start or preceded by whitespace/newline
    const match = text.match(/(^|[\s\n])@(\S+)$/);
    if (!match) return null;
    const fragment = match[2];
    if (!fragment) return null;  // bare @ with nothing after
    return { node, endOffset: range.startOffset, fragment, startOffset: range.startOffset - fragment.length - 1 };
  }

  async function _search(fragment) {
    try {
      const r = await fetch(`${API}/files/search?q=${encodeURIComponent(fragment)}&limit=12`);
      return await r.json();
    } catch { return []; }
  }

  function _positionDropdown(inputEl) {
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) return;
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    const dd = _getDD();
    const spaceBelow = window.innerHeight - rect.bottom;
    if (spaceBelow > 240) {
      dd.style.top = `${rect.bottom + window.scrollY + 4}px`;
      dd.style.bottom = 'auto';
    } else {
      dd.style.bottom = `${window.innerHeight - rect.top + 4}px`;
      dd.style.top = 'auto';
    }
    dd.style.left = `${Math.min(rect.left + window.scrollX, window.innerWidth - 500)}px`;
  }

  function _render(results, inputEl) {
    const dd = _getDD();
    _results = results;
    _activeIdx = -1;
    if (!results.length) { _hide(); return; }
    dd.innerHTML = results.map((r, i) => `
      <div class="at-mention-item" data-idx="${i}">
        <span class="at-mention-item-icon">${r.type === 'dir' ? '📁' : '📄'}</span>
        <span class="at-mention-item-name">${esc(r.filename)}</span>
        <span class="at-mention-item-path">${esc(r.repo)}/${esc(r.relative_path.replace(r.filename, ''))}</span>
      </div>`).join('');
    dd.querySelectorAll('.at-mention-item').forEach((el, i) => {
      el.addEventListener('mousedown', e => { e.preventDefault(); _select(i, inputEl); });
    });
    _positionDropdown(inputEl);
    dd.style.display = 'block';
  }

  function _setActive(idx) {
    const dd = _getDD();
    dd.querySelectorAll('.at-mention-item').forEach((el, i) => {
      el.classList.toggle('active', i === idx);
    });
    _activeIdx = idx;
  }

  function _select(idx, inputEl) {
    const r = _results[idx];
    if (!r) return;
    const info = _getAtFragment();
    if (!info) { _hide(); return; }

    // Replace @fragment with a chip span
    const { node, startOffset, endOffset } = info;
    const range = document.createRange();
    // startOffset points to the @ char — include it
    const atStart = startOffset; // position of @
    range.setStart(node, atStart);
    range.setEnd(node, endOffset);
    range.deleteContents();

    const chip = document.createElement('span');
    chip.className = 'at-chip';
    chip.contentEditable = 'false';
    chip.dataset.repo = r.repo;
    chip.dataset.path = r.relative_path;
    chip.textContent = `@${r.filename}`;
    range.insertNode(chip);

    // Move caret after chip + space
    const space = document.createTextNode(' ');
    chip.after(space);
    const newRange = document.createRange();
    newRange.setStartAfter(space);
    newRange.collapse(true);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(newRange);

    _hide();
    inputEl.dispatchEvent(new Event('at-change'));
  }

  // Delegated input handler
  function _onInput(e) {
    const el = e.target.closest('[data-at-input]');
    if (!el) return;
    _activeInput = el;
    clearTimeout(_timer);
    const info = _getAtFragment();
    if (!info) { _hide(); return; }
    _timer = setTimeout(async () => {
      const results = await _search(info.fragment);
      if (_activeInput === el) _render(results, el);
    }, 250);
  }

  // Delegated keydown handler
  function _onKeydown(e) {
    const el = e.target.closest('[data-at-input]');
    if (!el) return;
    const dd = _getDD();
    if (dd.style.display === 'none') return;
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      _setActive(Math.min(_activeIdx + 1, _results.length - 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      _setActive(Math.max(_activeIdx - 1, 0));
    } else if (e.key === 'Enter' && _activeIdx >= 0) {
      e.preventDefault();
      _select(_activeIdx, el);
    } else if (e.key === 'Escape') {
      _hide();
    }
  }

  document.addEventListener('input', _onInput);
  document.addEventListener('keydown', _onKeydown);
  document.addEventListener('click', e => {
    if (!e.target.closest('[data-at-input]') && !e.target.closest('.at-mention-dropdown')) _hide();
  });

  return {
    /** Read text + refs from a [data-at-input] element */
    read(el) {
      const refs = [];
      let text = '';
      el.childNodes.forEach(node => {
        if (node.nodeType === Node.TEXT_NODE) {
          text += node.textContent.replace(/ /g, ' ');
        } else if (node.nodeType === Node.ELEMENT_NODE && node.classList.contains('at-chip')) {
          text += `@${node.dataset.path}`;
          refs.push({ repo: node.dataset.repo, relative_path: node.dataset.path });
        } else if (node.nodeType === Node.ELEMENT_NODE) {
          // nested div (Enter key in contenteditable creates divs)
          const inner = node.textContent.replace(/ /g, ' ');
          text += (text.endsWith('\n') ? '' : '\n') + inner;
        }
      });
      return { text: text.trim(), refs };
    },
    /** Clear a [data-at-input] element */
    clear(el) { if (el) el.innerHTML = ''; }
  };
})();

// ── Jira live search ──────────────────────────────────────────────────────────
let _jiraAvailable = null;
let _jiraBackend = 'client';
let _jiraSearchTimer = null;
let _jiraFetchTimer = null;

async function fetchJiraTicketPreview(raw) {
  // Parse ticket ID from raw value (ID or URL)
  let ticketId = null;
  const urlMatch = raw.match(/\/browse\/([A-Z][A-Z0-9_]+-\d+)/i);
  if (urlMatch) ticketId = urlMatch[1].toUpperCase();
  else if (/^[A-Z][A-Z0-9_]+-\d+$/i.test(raw.trim())) ticketId = raw.trim().toUpperCase();

  const preview = document.getElementById('jira-ticket-preview');
  const fetching = document.getElementById('jira-ticket-fetching');
  const content = document.getElementById('jira-ticket-content');

  if (!ticketId) {
    if (preview) preview.classList.remove('visible');
    return;
  }

  clearTimeout(_jiraFetchTimer);
  _jiraFetchTimer = setTimeout(async () => {
    if (preview) preview.classList.add('visible');
    if (fetching) fetching.style.display = 'flex';
    if (content) content.style.display = 'none';
    try {
      const r = await fetch(`${API}/jira/ticket?id=${encodeURIComponent(ticketId)}`);
      if (!r.ok) throw new Error(await r.text());
      const t = await r.json();
      if (fetching) fetching.style.display = 'none';
      if (content) content.style.display = 'block';
      document.getElementById('jira-preview-id').textContent = t.id;
      document.getElementById('jira-preview-summary').textContent = t.summary;
      document.getElementById('jira-preview-meta').innerHTML =
        [t.status, t.priority, t.sprint ? `🏃 ${t.sprint}` : '', t.assignee ? `👤 ${t.assignee}` : '']
          .filter(Boolean).map(v => `<span>${esc(v)}</span>`).join('');

      // Build checklist — if no subtasks, show the ticket itself as one item
      const items = t.subtasks?.length
        ? t.subtasks
        : [{ id: t.id, summary: t.summary }];
      const listEl = document.getElementById('jira-subtask-list');
      listEl.innerHTML = items.map((s) => `
        <div class="jira-subtask-item" onclick="this.querySelector('input').click()">
          <input type="checkbox" class="jira-subtask-cb" value="${esc(s.id)}"
            data-summary="${esc(s.summary)}" checked onclick="event.stopPropagation()" />
          <span class="jira-subtask-label">
            <code>${esc(s.id)}</code>${esc(s.summary)}${s.status ? ` <span style="color:var(--text-dim);font-size:9px">[${esc(s.status)}]</span>` : ''}
          </span>
        </div>`).join('');
    } catch (e) {
      if (fetching) fetching.style.display = 'none';
      if (content) { content.style.display = 'block'; }
      document.getElementById('jira-preview-id').textContent = ticketId;
      document.getElementById('jira-preview-summary').textContent = `Could not fetch: ${e.message}`;
      document.getElementById('jira-preview-meta').textContent = '';
      document.getElementById('jira-subtask-list').innerHTML = `
        <label class="jira-subtask-item">
          <input type="checkbox" class="jira-subtask-cb" value="${esc(ticketId)}" data-summary="" checked />
          <span class="jira-subtask-label">${esc(ticketId)}</span>
        </label>`;
    }
  }, 600);
}

function _selectedJiraSubtasks() {
  return Array.from(document.querySelectorAll('.jira-subtask-cb:checked'))
    .map(cb => ({ id: cb.value, summary: cb.dataset.summary }));
}
let _jiraDropdownActive = -1;  // keyboard nav index

async function _initJiraStatus() {
  // Always re-check on modal open — MCP status can change between sessions
  try {
    const r = await fetch(`${API}/jira/status`);
    const d = await r.json();
    _jiraAvailable = d.available;
    _jiraBackend = d.backend || 'client';
  } catch { _jiraAvailable = false; }
  _renderJiraHint();
}

function _renderJiraHint() {
  const el = document.getElementById('jira-status-hint');
  if (!el) return;
  if (_jiraAvailable) {
    el.className = 'jira-status-hint';
    const via = _jiraBackend === 'mcp' ? 'via MCP' : 'via REST';
    el.innerHTML = `<span style="color:var(--success);font-weight:500">✓ Jira connected</span> <span style="color:var(--text-dim)">${via} — type to search</span>`;
  } else {
    el.className = 'jira-status-hint warn';
    const reason = _jiraBackend === 'mcp'
      ? '⚠ Jira MCP server not active — check MCP panel'
      : '⚠ Jira connection unavailable — enter ticket ID manually';
    el.textContent = reason;
  }
}

function onJiraInput(val) {
  clearTimeout(_jiraSearchTimer);
  clearTimeout(_jiraFetchTimer);
  _closeJiraDropdown();
  const v = val.trim();
  if (!v || v.length < 8) return;

  const isFullId  = /^[A-Z][A-Z0-9_]+-\d+$/i.test(v);
  const isFullUrl = /\/browse\/[A-Z][A-Z0-9_]+-\d+/i.test(v);

  if (isFullId || isFullUrl) {
    _jiraFetchTimer = setTimeout(() => fetchJiraTicketPreview(v), 250);
  }

  if (_jiraAvailable && !isFullUrl) {
    _jiraSearchTimer = setTimeout(() => _runJiraSearch(v), 300);
  }
}

async function _runJiraSearch(q) {
  try {
    const r = await fetch(`${API}/jira/search?q=${encodeURIComponent(q)}`);
    const results = await r.json();
    _renderJiraDropdown(results);
  } catch { _closeJiraDropdown(); }
}

function _renderJiraDropdown(results) {
  const dd = document.getElementById('jira-dropdown');
  if (!dd) return;
  if (!results.length) { _closeJiraDropdown(); return; }
  _jiraDropdownActive = -1;
  dd.innerHTML = results.map((r, i) => `
    <div class="jira-dropdown-item" data-idx="${i}" data-id="${esc(r.id)}"
         onmousedown="selectJiraResult('${esc(r.id)}')">
      <div class="jira-dropdown-id">${esc(r.id)}</div>
      <div class="jira-dropdown-summary">${esc(r.summary)}</div>
      <div class="jira-dropdown-meta">${esc(r.status)}${r.priority ? ' · ' + esc(r.priority) : ''}</div>
    </div>`).join('');
  dd.style.display = 'block';
}

function selectJiraResult(id) {
  document.getElementById('ticket-input').value = id;
  _closeJiraDropdown();
  fetchJiraTicketPreview(id);
}

function _closeJiraDropdown() {
  const dd = document.getElementById('jira-dropdown');
  if (dd) dd.style.display = 'none';
  _jiraDropdownActive = -1;
}

function onJiraKeydown(e) {
  const dd = document.getElementById('jira-dropdown');
  const ddOpen = dd && dd.style.display !== 'none';
  if (e.key === 'Enter') {
    if (ddOpen && _jiraDropdownActive >= 0) {
      e.preventDefault();
      const items = dd.querySelectorAll('.jira-dropdown-item');
      selectJiraResult(items[_jiraDropdownActive].dataset.id);
    } else {
      // No dropdown or no selection — fetch ticket preview immediately
      e.preventDefault();
      const val = document.getElementById('ticket-input').value.trim();
      if (val) { clearTimeout(_jiraFetchTimer); fetchJiraTicketPreview(val); }
    }
    return;
  }
  if (!ddOpen) return;
  const items = dd.querySelectorAll('.jira-dropdown-item');
  if (e.key === 'ArrowDown') {
    e.preventDefault();
    _jiraDropdownActive = Math.min(_jiraDropdownActive + 1, items.length - 1);
    items.forEach((el, i) => el.style.background = i === _jiraDropdownActive ? 'var(--bg)' : '');
  } else if (e.key === 'ArrowUp') {
    e.preventDefault();
    _jiraDropdownActive = Math.max(_jiraDropdownActive - 1, 0);
    items.forEach((el, i) => el.style.background = i === _jiraDropdownActive ? 'var(--bg)' : '');
  } else if (e.key === 'Escape') {
    _closeJiraDropdown();
  }
}

// close dropdown on outside click
document.addEventListener('click', e => {
  if (!e.target.closest('.jira-search-wrap')) _closeJiraDropdown();
});

// ── Guidelines management ─────────────────────────────────────────────────────
let _guidelinesCache = [];

async function renderGuidelinesList() {
  const container = document.getElementById('guidelines-list');
  if (!container) return;
  try {
    const r = await fetch(`${API}/guidelines`);
    _guidelinesCache = await r.json();
    if (!_guidelinesCache.length) {
      container.innerHTML = '<div style="font-size:11px;color:var(--text-dim)">No guidelines files. Upload a .md file to add rules for the LLM.</div>';
      return;
    }
    container.innerHTML = _guidelinesCache.map(g => `
      <div class="guideline-row">
        <input type="checkbox" id="gl-${esc(g.filename)}" value="${esc(g.filename)}" checked />
        <span class="guideline-row-name" title="${esc(g.name)}">${esc(g.name)}</span>
        <span class="guideline-row-preview" title="${esc(g.content_preview)}">${esc(g.content_preview)}</span>
        <button class="guideline-row-del" onclick="deleteGuideline('${esc(g.filename)}')" title="Remove">×</button>
      </div>`).join('');
  } catch {
    container.innerHTML = '<div style="font-size:11px;color:var(--error)">Failed to load guidelines</div>';
  }
}

async function uploadGuideline(input) {
  const file = input.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append('file', file);
  fd.append('name', file.name.replace(/\.[^.]+$/, ''));
  try {
    const r = await fetch(`${API}/guidelines/upload`, { method: 'POST', body: fd });
    const data = await r.json();
    if (!r.ok) { alert(`Upload failed: ${data.detail || JSON.stringify(data)}`); return; }
    renderGuidelinesList();
  } catch (e) { alert(`Upload failed: ${e.message}`); }
  input.value = '';
}

async function deleteGuideline(filename) {
  if (!confirm(`Remove guideline "${filename}"?`)) return;
  await fetch(`${API}/guidelines/${encodeURIComponent(filename)}`, { method: 'DELETE' });
  renderGuidelinesList();
}

function _selectedGuidelines() {
  return _guidelinesCache
    .filter(g => document.getElementById(`gl-${g.filename}`)?.checked)
    .map(g => g.filename);
}

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') hideModal();
  if (e.key === 'Enter' && e.ctrlKey && !document.getElementById('modal').classList.contains('hidden')) startPipeline();
});

async function startPipeline() {
  const raw = document.getElementById('ticket-input').value.trim();
  const textEl = document.getElementById('text-input');
  const { text: plainText, refs: plainRefs } = inputMode === 'text' ? _atMention.read(textEl) : { text: '', refs: [] };

  if (inputMode === 'jira' && !raw) { alert('Please enter a Jira ticket ID'); return; }
  if (inputMode === 'text' && !plainText) { alert('Please enter requirements text'); return; }

  // Parse ticket ID — accept bare ID or full Jira browse URL
  let ticketId = raw;
  if (inputMode === 'jira') {
    const urlMatch = raw.match(/\/browse\/([A-Z][A-Z0-9_]+-\d+)/i);
    if (urlMatch) {
      ticketId = urlMatch[1].toUpperCase();
    } else if (/^[A-Z][A-Z0-9_]+-\d+$/i.test(raw)) {
      ticketId = raw.toUpperCase();
    } else {
      alert('Invalid Jira details — enter a ticket ID (e.g. ARBSS-1234) or browse URL (e.g. https://jira.tools.sap/browse/ARBSS-1234)');
      return;
    }
    document.getElementById('ticket-input').value = ticketId;
  }

  const selectedGuidelines = _selectedGuidelines();
  hideModal();
  try {
    const body = { input_mode: inputMode, guidelines: selectedGuidelines, refs: plainRefs };
    if (inputMode === 'jira') {
      body.ticket_id = ticketId;
      const selectedSubs = _selectedJiraSubtasks();
      if (selectedSubs.length) body.selected_subtasks = selectedSubs;
    } else body.plain_text = plainText;

    const res = await fetch(`${API}/pipeline/start`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    if (!res.ok) throw new Error(await res.text());
    const data = await res.json();

    addTab({id: data.pipeline_id, label: data.label, inputMode: data.input_mode, status: 'starting', score: null, logEvents: [], activeStage: null, ticketData: {}, subtasks: []});
    setActiveTab(data.pipeline_id);
    subscribeToSSE(data.pipeline_id);
    saveTabs();
    renderTabs();
    renderPanel();
  } catch (e) { alert(`Failed to start pipeline: ${e.message}`); }
}

// ── Tab management ────────────────────────────────────────────────────────────
function addTab(data) {
  if (state.tabs.find(t => t.id === data.id)) return;
  state.tabs.push({
    id: data.id, label: data.label || data.id, inputMode: data.inputMode || 'jira',
    status: data.status || 'starting', score: data.score || null,
    logEvents: data.logEvents || [], activeStage: null, sse: null,
    ticketData: {}, subtasks: [], workerAssignments: {},
    planReasoning: '', feasibilityReport: {},
    inputTokens: 0, outputTokens: 0, expertInputTokens: 0, expertOutputTokens: 0,
  });
}
function removeTab(id) {
  const tab = state.tabs.find(t => t.id === id);
  if (tab?.sse) { tab.sse.close(); tab.sse = null; }
  state.tabs = state.tabs.filter(t => t.id !== id);
  if (state.activeTab === id) state.activeTab = state.tabs.length > 0 ? state.tabs[state.tabs.length - 1].id : null;
  saveTabs(); renderTabs(); renderPanel();
}
function setActiveTab(id) { state.activeTab = id; renderTabs(); renderPanel(); }
function saveTabs() {
  localStorage.setItem('pipeline_tabs', JSON.stringify(
    state.tabs.map(t => ({id: t.id, label: t.label, inputMode: t.inputMode, status: t.status, score: t.score}))
  ));
}

// ── SSE ───────────────────────────────────────────────────────────────────────
function subscribeToSSE(pid) {
  const tab = state.tabs.find(t => t.id === pid);
  if (!tab || tab.sse) return;

  // Pass current log length so server starts from where we left off — prevents replay
  const fromIndex = tab.logEvents.length;
  const es = new EventSource(`${API}/pipeline/${pid}/stream?from=${fromIndex}`);
  tab.sse = es;

  es.onmessage = (e) => {
    const msg = e.data;
    if (!msg) return;

    tab.logEvents.push(msg);

    if (msg === '[APPROVAL_REQUIRED]') {
      tab.status = 'awaiting_approval';
      stopStageTimer(pid);
      // Only freeze total accumulator if this is the FIRST approval (not a re-parse loop)
      // Re-parse loops (sendFeedback) should keep total counting
      if (_taskAccum[pid]?.stage_start && tab._firstApprovalDone) {
        // Re-parse feedback cycle — keep total running, just reset stage
        _taskAccum[pid].stage_start = null;
      } else if (_taskAccum[pid]?.stage_start) {
        _taskAccum[pid].accumulated_ms += Date.now() - _taskAccum[pid].stage_start;
        _taskAccum[pid].stage_start = null;
        tab._firstApprovalDone = true;
      }
      es.close(); tab.sse = null;
      fetchPipelineDetail(pid);
    } else if (msg === '[PLAN_APPROVAL_REQUIRED]') {
      tab.status = 'awaiting_plan_approval';
      stopStageTimer(pid);
      if (_taskAccum[pid]?.stage_start) {
        _taskAccum[pid].accumulated_ms += Date.now() - _taskAccum[pid].stage_start;
        _taskAccum[pid].stage_start = null;
      }
      es.close(); tab.sse = null;
      fetchPipelineDetail(pid);
    } else if (msg === '[FILE_APPROVAL_REQUIRED]') {
      tab.status = 'awaiting_file_approval';
      stopStageTimer(pid);
      if (_taskAccum[pid]?.stage_start) {
        _taskAccum[pid].accumulated_ms += Date.now() - _taskAccum[pid].stage_start;
        _taskAccum[pid].stage_start = null;
      }
      es.close(); tab.sse = null;
      fetchPipelineDetail(pid);
    } else if (msg.startsWith('[DONE]')) {
      const sm = msg.match(/status=(\w+)/);
      const sc = msg.match(/score=([\d.]+)/);
      if (sm) tab.status = sm[1];
      if (sc) tab.score = parseFloat(sc[1]);
      stopStageTimer(pid);
      stopTaskTimer(pid);
      es.close(); tab.sse = null;
      saveTabs();
    } else {
      const wasRunning = tab.status === 'running';
      tab.status = 'running';
      if (!wasRunning) {
        startStageTimer(pid);
        startTaskTimer(pid);
      } else if (_taskAccum[pid] && !_taskAccum[pid].stage_start) {
        // Resuming after approval wait — restart stage_start tracking
        _taskAccum[pid].stage_start = Date.now();
      }
      for (const s of STAGES) {
        if (s.keys.some(k => msg.includes(k + ':') || msg.includes('[' + k + ']'))) {
          if (tab.activeStage !== s.key) {
            tab.activeStage = s.key;
            startStageTimer(pid);
          }
          break;
        }
      }

      // Append log line directly without full re-render to preserve timer DOM element
      if (state.activeTab === pid) {
        const logEl = document.getElementById(`log-${pid}`);
        if (logEl) {
          const cls = msg.includes('ERROR')||msg.includes('FAIL') ? 'err'
                    : msg.includes('checkstyle')||msg.includes('coverage')||msg.includes('review') ? 'gate'
                    : msg.includes('WARNING')||msg.includes('violations') ? 'warn'
                    : msg.includes('✓')||msg.includes('PASS')||msg.includes('clean') ? 'ok' : 'info';
          const div = document.createElement('div');
          div.className = `ln ${cls}`;
          div.textContent = msg;
          logEl.appendChild(div);
          logEl.scrollTop = logEl.scrollHeight;
          // Update log count in header
          const hdr = document.getElementById(`log-hdr-${pid}`);
          if (hdr) hdr.textContent = `Live Log — ${tab.logEvents.length} events`;
          renderTabs();
          return; // skip full renderPanel
        }
      }
    }
    if (state.activeTab === pid) renderPanel();
    renderTabs();
  };
  es.onerror = () => { if (tab.status === 'running') tab.status = 'error'; es.close(); tab.sse = null; renderTabs(); };
}

async function fetchPipelineDetail(pid) {
  try {
    const res = await fetch(`${API}/pipeline/${pid}`);
    if (!res.ok) return;
    const data = await res.json();
    const tab = state.tabs.find(t => t.id === pid);
    if (!tab) return;
    // Replace with server's deduplicated log (don't merge — avoids re-duplication after interrupts)
    tab.logEvents = data.log_events || [];
    if (data.session_title && data.session_title !== tab.label) {
      tab.label = data.session_title;
      saveTabs();
    }
    tab.status = data.status;
    tab.score = data.quality_score;
    tab.ticketData = data.ticket_data || {};
    tab.subtasks = data.subtasks || [];
    tab.workerAssignments = data.worker_assignments || {};
    tab.planReasoning = data.plan_reasoning || '';
    tab.feasibilityReport = data.feasibility_report || {};
    tab.requirementsQuestions = data.requirements_questions || [];
    tab.planQuestions = data.plan_questions || [];
    tab.inputTokens = data.total_input_tokens || 0;
    tab.outputTokens = data.total_output_tokens || 0;
    tab.expertInputTokens = data.expert_input_tokens || 0;
    tab.expertOutputTokens = data.expert_output_tokens || 0;
    tab.pendingWrites = data.pending_writes || [];

    if (state.activeTab === pid) renderPanel();
    renderTabs();
  } catch {}
}

// ── Approval actions ──────────────────────────────────────────────────────────
// ── Clarification question system ─────────────────────────────────────────────
const _questionAnswers = {}; // pid → {questionId: answer}

function renderQuestions(questions, pid, gate) {
  if (!questions || !questions.length) return '';
  const answered = (_questionAnswers[pid] || {});
  const allAnswered = questions.every(q => answered[q.id]);
  return `
    <div class="clarification-section">
      <div class="clarification-header">
        💬 ${questions.length} clarification${questions.length > 1 ? 's' : ''} needed
        <span style="font-weight:400;color:var(--text-dim)">(answer to improve accuracy)</span>
        <span class="clarification-skip" onclick="skipAllQuestions('${esc(pid)}','${esc(gate)}')">Skip all →</span>
      </div>
      ${questions.map(q => {
        const ans = answered[q.id];
        return `
        <div class="clarification-card ${ans ? 'answered' : ''}" id="qcard-${esc(pid)}-${esc(q.id)}">
          <div class="clarification-question">${esc(q.question)}</div>
          <div class="clarification-options">
            ${(q.suggestions || []).map((s, i) => {
              const val = typeof s === 'object' ? s.value : s;
              const lbl = typeof s === 'object' ? s.label : s;
              const sel = ans === val ? 'selected' : '';
              return `<label class="clarification-option ${sel}" onclick="answerQuestion('${esc(pid)}','${esc(q.id)}','${esc(val)}','${esc(gate)}')">
                <input type="radio" name="q-${esc(pid)}-${esc(q.id)}" value="${esc(val)}" ${ans===val?'checked':''}/>
                ${esc(lbl)}
              </label>`;
            }).join('')}
            ${q.allows_custom !== false ? `
            <div class="clarification-custom">
              <input type="radio" name="q-${esc(pid)}-${esc(q.id)}" value="__custom__" ${ans&&!q.suggestions?.find(s=>(s.value||s)===ans)?'checked':''}
                onchange="document.getElementById('custom-${esc(pid)}-${esc(q.id)}').focus()"/>
              <input type="text" id="custom-${esc(pid)}-${esc(q.id)}"
                placeholder="Custom answer..."
                value="${ans && !q.suggestions?.find(s=>(s.value||s)===ans) ? esc(ans) : ''}"
                oninput="answerQuestion('${esc(pid)}','${esc(q.id)}',this.value,'${esc(gate)}')" />
            </div>` : ''}
          </div>
        </div>`;
      }).join('')}
    </div>`;
}

function answerQuestion(pid, qid, value, gate) {
  if (!_questionAnswers[pid]) _questionAnswers[pid] = {};
  _questionAnswers[pid][qid] = value;
  // Update card styling
  const card = document.getElementById(`qcard-${pid}-${qid}`);
  if (card) card.classList.add('answered');
  // Update approve button state
  _updateApproveButton(pid, gate);
}

function skipAllQuestions(pid, gate) {
  const tab = state.tabs.find(t => t.id === pid);
  if (!tab) return;
  const questions = gate === 'requirements'
    ? (tab.requirementsQuestions || [])
    : (tab.planQuestions || []);
  if (!_questionAnswers[pid]) _questionAnswers[pid] = {};
  questions.forEach(q => { if (!_questionAnswers[pid][q.id]) _questionAnswers[pid][q.id] = '__skip__'; });
  _updateApproveButton(pid, gate);
  // Re-render to show answered state
  renderPanel();
}

function _updateApproveButton(pid, gate) {
  const tab = state.tabs.find(t => t.id === pid);
  if (!tab) return;
  const questions = gate === 'requirements'
    ? (tab.requirementsQuestions || [])
    : (tab.planQuestions || []);
  const answered = _questionAnswers[pid] || {};
  const allAnswered = questions.every(q => answered[q.id]);
  const btnId = gate === 'requirements' ? `approve-btn-${pid}` : `approve-plan-btn-${pid}`;
  const btn = document.getElementById(btnId);
  if (btn) btn.disabled = !allAnswered;
}

async function approvePipeline(pid) {
  const answers = _questionAnswers[pid] || {};
  // Filter out skip markers
  const cleanAnswers = Object.fromEntries(
    Object.entries(answers).filter(([,v]) => v !== '__skip__')
  );
  try {
    await fetch(`${API}/pipeline/${pid}/approve`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({answers: cleanAnswers}),
    });
    const tab = state.tabs.find(t => t.id === pid);
    if (tab) { tab.status = 'running'; tab.logEvents.push(`[${ts()}] ✓ Requirements approved by user`); }
    delete _questionAnswers[pid];
    subscribeToSSE(pid);
    renderTabs(); renderPanel();
    // Restart timers — renderPanel() recreated elements at 00:00; approval wait is not counted
    startStageTimer(pid);
    if (_taskAccum[pid]) _taskAccum[pid].stage_start = Date.now();
    else startTaskTimer(pid);
  } catch (e) { alert(`Approve failed: ${e.message}`); }
}

function toggleAcEdit(pid) {
  const view = document.getElementById(`ac-view-${pid}`);
  const edit = document.getElementById(`ac-edit-${pid}`);
  const btn = document.getElementById(`ac-edit-btn-${pid}`);
  if (!view || !edit) return;
  const isEditing = edit.style.display !== 'none';
  view.style.display = isEditing ? 'block' : 'none';
  edit.style.display = isEditing ? 'none' : 'flex';
  if (btn) btn.textContent = isEditing ? '✏ Edit' : '✕ Cancel';
}

function cancelAcEdit(pid) {
  const view = document.getElementById(`ac-view-${pid}`);
  const edit = document.getElementById(`ac-edit-${pid}`);
  const btn = document.getElementById(`ac-edit-btn-${pid}`);
  if (view) view.style.display = 'block';
  if (edit) edit.style.display = 'none';
  if (btn) btn.textContent = '✏ Edit';
}

async function saveAc(pid) {
  const textarea = document.getElementById(`ac-textarea-${pid}`);
  if (!textarea) return;
  const lines = textarea.value.split('\n').map(l => l.trim()).filter(Boolean);
  if (!lines.length) { alert('Please enter at least one acceptance criterion.'); return; }
  try {
    const res = await fetch(`${API}/pipeline/${pid}/update-ac`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({acceptance_criteria: lines}),
    });
    if (!res.ok) { const d = await res.json(); alert(`Save failed: ${d.detail}`); return; }
    // Update local tab state
    const tab = state.tabs.find(t => t.id === pid);
    if (tab && tab.ticketData) {
      tab.ticketData.acceptance_criteria = lines;
    }
    cancelAcEdit(pid);
    renderPanel();  // re-render to show updated AC in view mode
  } catch (e) { alert(`Save failed: ${e.message}`); }
}

async function approvePlan(pid) {
  const answers = _questionAnswers[pid] || {};
  const cleanAnswers = Object.fromEntries(
    Object.entries(answers).filter(([,v]) => v !== '__skip__')
  );
  try {
    await fetch(`${API}/pipeline/${pid}/approve-plan`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({answers: cleanAnswers}),
    });
    const tab = state.tabs.find(t => t.id === pid);
    if (tab) { tab.status = 'running'; tab.logEvents.push(`[${ts()}] ✓ Technical plan approved — starting workers`); }
    delete _questionAnswers[pid];
    subscribeToSSE(pid);
    renderTabs(); renderPanel();
    startStageTimer(pid);
    if (_taskAccum[pid]) _taskAccum[pid].stage_start = Date.now();
    else startTaskTimer(pid);
  } catch (e) { alert(`Approve plan failed: ${e.message}`); }
}

function _buildFeedbackWithAnswers(pid, feedbackText, gate) {
  const answers = _questionAnswers[pid] || {};
  const cleanAnswers = Object.fromEntries(
    Object.entries(answers).filter(([,v]) => v !== '__skip__')
  );

  let qaText = '';
  if (Object.keys(cleanAnswers).length > 0) {
    const tab = state.tabs.find(t => t.id === pid);
    const questions = gate === 'plan'
      ? (tab?.planQuestions || [])
      : (tab?.requirementsQuestions || []);
    qaText = questions
      .filter(q => cleanAnswers[q.id])
      .map(q => `Q: ${q.question}\nA: ${cleanAnswers[q.id]}`)
      .join('\n\n');
  }

  if (qaText && feedbackText) return qaText + '\n\nAdditional feedback:\n' + feedbackText;
  if (qaText) return qaText;
  return feedbackText;
}

async function replanPipeline(pid) {
  const el = document.getElementById(`plan-feedback-${pid}`);
  const { text: fb, refs } = el ? _atMention.read(el) : { text: '', refs: [] };
  const fullFeedback = _buildFeedbackWithAnswers(pid, fb, 'plan');
  if (!fullFeedback) { alert('Please enter feedback or answer questions before requesting a re-plan'); return; }
  try {
    await fetch(`${API}/pipeline/${pid}/replan`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({feedback: fullFeedback, refs}),
    });
    const tab = state.tabs.find(t => t.id === pid);
    if (tab) { tab.status = 'running'; tab.logEvents.push(`[${ts()}] Re-plan requested: ${fb.substring(0, 60)}`); }
    subscribeToSSE(pid);
    renderTabs(); renderPanel();
    startStageTimer(pid);
    if (_taskAccum[pid]) _taskAccum[pid].stage_start = Date.now();
    else startTaskTimer(pid);
  } catch (e) { alert(`Re-plan failed: ${e.message}`); }
}

async function sendFeedback(pid) {
  const el = document.getElementById(`feedback-${pid}`);
  const { text: fb, refs } = el ? _atMention.read(el) : { text: '', refs: [] };
  const fullFeedback = _buildFeedbackWithAnswers(pid, fb, 'requirements');
  if (!fullFeedback) { alert('Please enter feedback before submitting'); return; }
  try {
    await fetch(`${API}/pipeline/${pid}/feedback`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({feedback: fullFeedback, refs}),
    });
    const tab = state.tabs.find(t => t.id === pid);
    if (tab) {
      tab.status = 'running';
      tab._firstApprovalDone = true;  // mark as re-parse loop so total timer keeps running
      tab.logEvents.push(`[${ts()}] Feedback sent: ${fb.substring(0, 60)}`);
    }
    subscribeToSSE(pid);
    renderTabs(); renderPanel();
    startStageTimer(pid);
    if (_taskAccum[pid]) _taskAccum[pid].stage_start = Date.now();
    else startTaskTimer(pid);
  } catch (e) { alert(`Feedback failed: ${e.message}`); }
}

// ── File approval panel ───────────────────────────────────────────────────────
const _fileDecisions = {}; // pid → {idx: {status, feedback}}

function renderFileApprovalPanel(tab) {
  if (tab.status !== 'awaiting_file_approval') return '';
  const pending = tab.pendingWrites || [];
  if (!pending.length) return '';

  const pid = tab.id;
  if (!_fileDecisions[pid]) _fileDecisions[pid] = {};

  const fileCards = pending.map((pw, idx) => {
    const decision = _fileDecisions[pid][idx] || {};
    const icon = pw.action === 'create' ? '📄' : '✏️';
    const actionLabel = pw.action === 'create' ? 'NEW' : 'MODIFY';
    const actionColor = pw.action === 'create' ? 'var(--success)' : 'var(--warn)';
    const statusCls = decision.status === 'approved' ? 'ok' : decision.status === 'skipped' ? 'dim' : decision.status === 'feedback' ? 'warn' : '';
    const reworkNote = pw.rework_count > 0 ? `<span style="font-size:9px;color:var(--warn)">rework #${pw.rework_count}</span>` : '';
    const preview = (pw.content || '').slice(0, 800);
    const lines = preview.split('\n').length;

    return `
      <div class="file-card ${statusCls}" style="margin-bottom:8px;padding:10px;background:var(--bg);border:1px solid var(--border);border-radius:5px">
        <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
          <span>${icon}</span>
          <span style="font-size:11px;font-weight:600;color:var(--text);font-family:var(--font-mono);flex:1;overflow:hidden;text-overflow:ellipsis">${esc(pw.path)}</span>
          <span style="font-size:9px;color:${actionColor};background:${actionColor}22;border-radius:3px;padding:1px 5px">${actionLabel}</span>
          <span style="font-size:9px;color:var(--text-dim)">${esc(pw.repo)}</span>
          ${reworkNote}
        </div>
        <details style="margin-bottom:8px">
          <summary style="font-size:10px;color:var(--text-dim);cursor:pointer">▸ Preview (${lines} lines)</summary>
          <pre style="margin-top:4px;font-size:10px;color:var(--text);background:var(--surface);border:1px solid var(--border);border-radius:4px;padding:8px;max-height:200px;overflow:auto;white-space:pre-wrap;word-break:break-word">${esc(preview)}${pw.content.length > 800 ? '\n...' : ''}</pre>
        </details>
        <div style="display:flex;gap:6px;align-items:center">
          <button onclick="setFileDecision('${pid}',${idx},'approved')"
            style="background:${decision.status==='approved'?'var(--success)':'var(--surface)'};color:${decision.status==='approved'?'#fff':'var(--text)'};border:1px solid var(--border);border-radius:4px;padding:3px 10px;font-size:11px;cursor:pointer">
            ✓ Approve</button>
          <button onclick="setFileDecision('${pid}',${idx},'skipped')"
            style="background:${decision.status==='skipped'?'var(--error)':'var(--surface)'};color:${decision.status==='skipped'?'#fff':'var(--text)'};border:1px solid var(--border);border-radius:4px;padding:3px 10px;font-size:11px;cursor:pointer">
            ✗ Skip</button>
          <button onclick="toggleFileFeedback('${pid}',${idx})"
            style="background:${decision.status==='feedback'?'var(--warn)':'var(--surface)'};color:${decision.status==='feedback'?'#fff':'var(--text)'};border:1px solid var(--border);border-radius:4px;padding:3px 10px;font-size:11px;cursor:pointer">
            💬 Feedback</button>
        </div>
        <div id="file-fb-${pid}-${idx}" style="display:${decision.status==='feedback'?'flex':'none'};margin-top:6px;gap:6px">
          <input type="text" id="file-fb-input-${pid}-${idx}" placeholder="What should be changed?"
            value="${esc(decision.feedback || '')}"
            oninput="_fileDecisions['${pid}'][${idx}].feedback=this.value"
            style="flex:1;background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:5px 8px;color:var(--text);font-size:11px" />
        </div>
      </div>`;
  }).join('');

  const allDecided = pending.every((_, idx) => _fileDecisions[pid][idx]?.status);
  const hasFeedback = Object.values(_fileDecisions[pid] || {}).some(d => d.status === 'feedback');

  return `
    <div class="approval-panel" style="max-height:70vh;overflow-y:auto">
      <div class="approval-title" style="color:var(--accent)">📝 Review Generated Files</div>
      <div style="font-size:11px;color:var(--text-dim);margin-bottom:8px">
        Review each file before it's written to disk. Approve, skip, or provide feedback for rework (max 3 loops).
      </div>
      <div style="display:flex;gap:6px;margin-bottom:10px">
        <button onclick="approveAllFiles('${pid}')"
          style="background:var(--success);color:#fff;border:none;border-radius:4px;padding:4px 12px;font-size:11px;cursor:pointer">
          ✓ Approve All</button>
        <button onclick="skipAllFiles('${pid}')"
          style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:4px;padding:4px 12px;font-size:11px;cursor:pointer">
          ✗ Skip All</button>
      </div>
      ${fileCards}
      <div class="approval-actions" style="margin-top:10px">
        <button class="btn-approve" onclick="submitFileDecisions('${pid}')" ${!allDecided ? 'disabled' : ''}>
          ${hasFeedback ? '🔄 Rework Feedback Files' : '✓ Write Approved Files'}</button>
      </div>
    </div>`;
}

function setFileDecision(pid, idx, status) {
  if (!_fileDecisions[pid]) _fileDecisions[pid] = {};
  _fileDecisions[pid][idx] = { status, feedback: _fileDecisions[pid][idx]?.feedback || '' };
  if (status === 'feedback') {
    const el = document.getElementById(`file-fb-${pid}-${idx}`);
    if (el) el.style.display = 'flex';
    setTimeout(() => document.getElementById(`file-fb-input-${pid}-${idx}`)?.focus(), 50);
  }
  renderPanel();
}

function toggleFileFeedback(pid, idx) {
  const current = _fileDecisions[pid]?.[idx]?.status;
  setFileDecision(pid, idx, current === 'feedback' ? undefined : 'feedback');
}

function approveAllFiles(pid) {
  const tab = state.tabs.find(t => t.id === pid);
  if (!tab) return;
  const pending = tab.pendingWrites || [];
  if (!_fileDecisions[pid]) _fileDecisions[pid] = {};
  pending.forEach((_, idx) => { _fileDecisions[pid][idx] = { status: 'approved', feedback: '' }; });
  renderPanel();
}

function skipAllFiles(pid) {
  const tab = state.tabs.find(t => t.id === pid);
  if (!tab) return;
  const pending = tab.pendingWrites || [];
  if (!_fileDecisions[pid]) _fileDecisions[pid] = {};
  pending.forEach((_, idx) => { _fileDecisions[pid][idx] = { status: 'skipped', feedback: '' }; });
  renderPanel();
}

async function submitFileDecisions(pid) {
  const tab = state.tabs.find(t => t.id === pid);
  if (!tab) return;
  const pending = tab.pendingWrites || [];
  const decisions = pending.map((pw, idx) => {
    const d = _fileDecisions[pid]?.[idx] || { status: 'approved', feedback: '' };
    return { path: pw.path, repo: pw.repo, status: d.status, feedback: d.feedback || '' };
  });

  try {
    await fetch(`${API}/pipeline/${pid}/approve-writes`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({decisions}),
    });
    tab.status = 'running';
    tab.logEvents.push(`[${ts()}] ✓ File decisions submitted`);
    delete _fileDecisions[pid];
    subscribeToSSE(pid);
    renderTabs(); renderPanel();
    startStageTimer(pid);
    if (_taskAccum[pid]) _taskAccum[pid].stage_start = Date.now();
    else startTaskTimer(pid);
  } catch (e) { alert(`Submit failed: ${e.message}`); }
}

function copySessionId(id) {
  navigator.clipboard.writeText(id).then(() => {
    const btn = document.getElementById(`copy-sid-${id}`);
    if (!btn) return;
    btn.textContent = '✓';
    btn.style.color = 'var(--success)';
    setTimeout(() => { btn.textContent = '⧉'; btn.style.color = ''; }, 600);
  });
}

async function saveSessionSnapshot(pid) {
  const btn = event.currentTarget;
  try {
    btn.textContent = '⏳';
    const totalMs = _taskAccum[pid]
      ? _taskAccum[pid].accumulated_ms + (Date.now() - (_taskAccum[pid].stage_start || Date.now()))
      : 0;
    const stepMs = _stageTimers[pid]
      ? Date.now() - _stageTimers[pid].start
      : 0;
    const r = await fetch(`${API}/pipeline/${pid}/snapshot`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({total_elapsed_ms: totalMs, step_elapsed_ms: stepMs}),
    });
    if (!r.ok) throw new Error(await r.text());
    btn.textContent = '✓';
    btn.style.color = 'var(--success)';
    setTimeout(() => { btn.textContent = '💾'; btn.style.color = ''; }, 1500);
  } catch (e) {
    btn.textContent = '💾';
    alert(`Save failed: ${e.message}`);
  }
}

// ── Render ────────────────────────────────────────────────────────────────────
function renderTabs() {
  document.getElementById('tabbar').innerHTML = state.tabs.map(tab => `
    <div class="tab ${tab.id === state.activeTab ? 'active' : ''} ${tab.readonly ? 'readonly' : ''}" onclick="setActiveTab('${tab.id}')">
      <span class="badge ${tab.status}"></span>
      <span>${esc(tab.label.substring(0,28))}${tab.readonly ? ' 📋' : ''}</span>
      <span class="close" onclick="event.stopPropagation();removeTab('${tab.id}')">&times;</span>
    </div>`).join('');
}

function renderPanel() {
  const empty = document.getElementById('empty-state');
  const container = document.getElementById('panel-container');
  if (!state.activeTab) { empty.classList.remove('hidden'); container.classList.add('hidden'); return; }
  empty.classList.add('hidden'); container.classList.remove('hidden');

  const tab = state.tabs.find(t => t.id === state.activeTab);
  if (!tab) return;

  const doneSt = inferDoneStages(tab.logEvents);
  const isAwaitingReq  = tab.status === 'awaiting_approval';
  const isAwaitingPlan = tab.status === 'awaiting_plan_approval';
  const stagesHtml = STAGES.map(s => {
    const done = doneSt.has(s.key);
    const active = !done && s.keys.some(k => k === tab.activeStage);
    // Approval-gate stages get orange highlight when pipeline is waiting
    const awaiting = !done && (
      (isAwaitingReq  && s.key === 'requirements_approval') ||
      (isAwaitingPlan && s.key === 'planning_approval')
    );
    const cls = done ? 'done' : awaiting ? 'awaiting' : active ? 'active' : 'pending';
    const st  = done ? '✓' : awaiting ? '⏸' : active ? '▶' : '○';
    return `<div class="stage ${cls}"><div class="sname">${s.label}</div><div class="sstatus">${st}</div></div>`;
  }).join('');

  // Only show quality bar when overseer has actually scored (score > 0)
  const scoreHtml = (tab.score != null && tab.score > 0) ? `
    <div class="score-bar">
      <span>Overseer Quality Check</span>
      <div class="score-track"><div class="score-fill" style="width:${Math.round(tab.score*100)}%"></div></div>
      <span>${Math.round(tab.score*100)}%</span>
    </div>` : '';

  // Requirements approval panel
  let approvalHtml = '';
  if (tab.status === 'awaiting_approval') {
    const td = tab.ticketData || {};
    const acs = (td.acceptance_criteria || []).map(ac => `<li>${esc(ac)}</li>`).join('');
    const subs = (tab.subtasks || []).map(s => `<li>${esc(s.description || '')}</li>`).join('');
    approvalHtml = `
      <div class="approval-panel">
        <div class="approval-title">⏸ Step 1 of 2: Confirm Requirements</div>
        <div style="font-size:11px;color:var(--text-dim)">Did the AI understand correctly what needs to be built?</div>
        <div>
          <div class="approval-section">Summary</div>
          <div class="approval-summary">${esc(td.summary || 'Parsing in progress...')}</div>
        </div>
        ${acs ? `<div><div class="approval-section">Acceptance Criteria</div><ul class="approval-list">${acs}</ul></div>` : ''}
        ${subs ? `<div><div class="approval-section">Subtasks (${tab.subtasks.length})</div><ul class="approval-list">${subs}</ul></div>` : ''}
        ${renderQuestions(tab.requirementsQuestions, tab.id, 'requirements')}
        <div>
          <div class="approval-section">Feedback (optional)</div>
          <div class="at-input feedback-input" id="feedback-${tab.id}" contenteditable="true" data-at-input="feedback"
               data-placeholder="e.g. You missed the validation requirement on publish. Use @filename to reference a file."></div>
        </div>
        <div class="approval-actions">
          <button class="btn-feedback" onclick="sendFeedback('${tab.id}')">Send Feedback &amp; Re-Parse</button>
          <button class="btn-approve" id="approve-btn-${tab.id}"
            onclick="approvePipeline('${tab.id}')"
            ${(tab.requirementsQuestions||[]).length && !(_questionAnswers[tab.id] && (tab.requirementsQuestions||[]).every(q => _questionAnswers[tab.id][q.id])) ? 'disabled' : ''}>
            ✓ Approve Requirements</button>
        </div>
      </div>`;
  }

  // Planning approval panel (pre-worker: user reviews technical plan)
  let planApprovalHtml = '';
  if (tab.status === 'awaiting_plan_approval') {
    const assignments = tab.workerAssignments || {};
    const reasoning = tab.planReasoning || '';
    const feasible = (tab.feasibilityReport || {}).feasible_subtasks || [];

    // Top-level reasoning from the planner
    const reasoningHtml = reasoning ? `
      <div style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:10px;font-size:12px;color:var(--text);line-height:1.6">
        ${esc(reasoning)}
      </div>` : '';

    // Feasibility analysis summary (what the scanner found)
    const feasibilityHtml = feasible.length ? `
      <details style="margin-top:6px">
        <summary style="font-size:11px;color:var(--text-dim);cursor:pointer;user-select:none">▸ Feasibility analysis (${feasible.length} subtask${feasible.length>1?'s':''} scanned)</summary>
        <div style="margin-top:6px;max-height:160px;overflow-y:auto">
          ${feasible.map(st => `
            <div style="margin-bottom:8px;font-size:11px">
              <div style="font-weight:600;color:var(--text)">${esc(st.description || '')}</div>
              ${(st.affected_repos||[]).length ? `<div style="color:var(--text-dim)">Repos: ${st.affected_repos.join(', ')}</div>` : ''}
              ${(st.affected_files||[]).length ? `<div style="color:var(--text-dim);font-family:var(--font-mono)">${st.affected_files.slice(0,3).map(f=>`<span>• ${esc(f)}</span>`).join('<br>')}</div>` : ''}
              ${st.notes ? `<div style="color:var(--info)">${esc(st.notes)}</div>` : ''}
            </div>`).join('<hr style="border-color:var(--border);margin:4px 0">')}
        </div>
      </details>` : '';

    // Per-repo cards
    const repoRows = Object.entries(assignments).map(([repo, task]) => {
      const modify = (task.files_to_modify || []).map(f => `<li style="color:var(--warn)">~ ${esc(f)}</li>`).join('');
      const create = (task.files_to_create || []).map(f => `<li style="color:var(--success)">+ ${esc(f)}</li>`).join('');
      const testFiles = (task.test_files || []).map(f => `<li style="color:var(--info)">✦ ${esc(f)}</li>`).join('');
      const why = task.why ? `<div style="font-size:11px;color:var(--text-dim);font-style:italic;margin-bottom:4px">${esc(task.why)}</div>` : '';
      const worktree = task.worktree_path ? `<div style="font-size:10px;color:var(--text-dim);margin-top:4px">Branch: ${esc(task.worktree_path.split('/').slice(-2).join('/'))}</div>` : '';
      const instr = task.instructions ? `
        <details style="margin-top:6px">
          <summary style="font-size:11px;color:var(--accent);cursor:pointer;user-select:none">▸ Step-by-step implementation plan</summary>
          <pre style="margin-top:6px;font-size:10px;color:var(--text);background:var(--bg);border:1px solid var(--border);border-radius:4px;padding:8px;white-space:pre-wrap;word-break:break-word;max-height:220px;overflow-y:auto">${esc(task.instructions)}</pre>
        </details>` : '';
      return `<div style="margin-bottom:10px;padding:10px;background:var(--bg);border:1px solid var(--border);border-radius:5px">
        <div style="font-size:12px;font-weight:600;color:var(--text);margin-bottom:4px">📦 ${esc(repo)}</div>
        ${why}
        <ul style="list-style:none;padding-left:10px;font-size:11px;font-family:var(--font-mono);line-height:1.8">${modify}${create}${testFiles}</ul>
        ${worktree}${instr}
      </div>`;
    }).join('');

    planApprovalHtml = `
      <div class="approval-panel plan-approval" style="max-height:70vh;overflow-y:auto">
        <div class="approval-title plan">🔍 Step 2 of 2: Review Technical Plan</div>
        <div style="font-size:11px;color:var(--text-dim);margin-bottom:4px">
          Review the AI's analysis and planned changes before any code is written.
          Expand sections for full detail. Send feedback to make the planner reconsider.
        </div>

        ${reasoningHtml || feasibilityHtml ? `
          <div>
            <div class="approval-section">Why these changes?</div>
            ${reasoningHtml}
            ${feasibilityHtml}
          </div>` : ''}

        <!-- Acceptance Criteria — editable before workers start -->
        <div>
          <div class="approval-section" style="display:flex;justify-content:space-between;align-items:center">
            <span>Acceptance Criteria</span>
            <button onclick="toggleAcEdit('${tab.id}')"
              style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:4px;padding:2px 8px;font-size:10px;cursor:pointer"
              id="ac-edit-btn-${tab.id}">✏ Edit</button>
          </div>
          <div id="ac-view-${tab.id}">
            ${(tab.ticketData?.acceptance_criteria || []).map((ac, i) =>
              `<div style="font-size:11px;padding:3px 0;color:var(--text)">
                <span style="color:var(--text-dim)">${i+1}.</span> ${esc(ac)}
              </div>`).join('') || '<div style="font-size:11px;color:var(--text-dim)">No ACs defined</div>'}
          </div>
          <div id="ac-edit-${tab.id}" style="display:none;flex-direction:column;gap:4px">
            <textarea id="ac-textarea-${tab.id}"
              style="width:100%;background:var(--bg);border:1px solid var(--accent);border-radius:5px;padding:8px;color:var(--text);font-size:11px;min-height:100px;resize:vertical"
              placeholder="One AC per line:&#10;AC1: User can view the PIR flag status&#10;AC2: System logs PIR events correctly"
              >${(tab.ticketData?.acceptance_criteria || []).join('\n')}</textarea>
            <div style="display:flex;gap:6px;justify-content:flex-end">
              <button onclick="cancelAcEdit('${tab.id}')"
                style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:4px;padding:3px 10px;font-size:11px;cursor:pointer">Cancel</button>
              <button onclick="saveAc('${tab.id}')"
                style="background:var(--success);color:#fff;border:none;border-radius:4px;padding:3px 10px;font-size:11px;cursor:pointer;font-weight:600">Save AC</button>
            </div>
          </div>
        </div>

        ${repoRows
          ? `<div><div class="approval-section">Planned changes per repo</div>${repoRows}</div>`
          : '<div style="font-size:12px;color:var(--text-dim)">Loading plan details...</div>'}

        ${renderQuestions(tab.planQuestions, tab.id, 'plan')}
        <div>
          <div class="approval-section">Feedback — tell the planner to reconsider (optional)</div>
          <div class="at-input feedback-input" id="plan-feedback-${tab.id}" contenteditable="true" data-at-input="plan-feedback"
               data-placeholder="e.g. The UOM field should be in SourcingEventItemsService. Use @filename to reference files."></div>
        </div>
        <div class="approval-actions">
          <button class="btn-feedback" onclick="replanPipeline('${tab.id}')">🔄 Re-plan with Feedback</button>
          <button class="btn-approve" id="approve-plan-btn-${tab.id}"
            onclick="approvePlan('${tab.id}')"
            ${(tab.planQuestions||[]).length && !(_questionAnswers[tab.id] && (tab.planQuestions||[]).every(q => _questionAnswers[tab.id][q.id])) ? 'disabled' : ''}>
            ✓ Approve Plan — Start Workers</button>
        </div>
      </div>`;
  }

  const logHtml = tab.logEvents.map(line => {
    const cls = line.startsWith('[REASONING]') ? 'reasoning'
              : line.startsWith('[DONE]') || line.includes('BUILD SUCCESS') || line.includes('clean') || line.includes('✓') ? 'ok'
              : line.includes('ERROR') || line.includes('FAILED') || line.includes('FAIL') ? 'err'
              : line.includes('checkstyle') || line.includes('coverage') || line.includes('review') ? 'gate'
              : line.includes('WARNING') || line.includes('violations') ? 'warn' : 'info';
    return `<div class="ln ${cls}">${esc(line)}</div>`;
  }).join('');

  const isActivelyRunning = tab.status === 'running' || tab.status === 'starting';
  const isRunning = isActivelyRunning; // kept for legacy references
  const isWaiting = tab.status === 'awaiting_approval' || tab.status === 'awaiting_plan_approval';
  const showTimers = isActivelyRunning || isWaiting;

  const localTok = (tab.inputTokens || 0) + (tab.outputTokens || 0);
  const expertTok = (tab.expertInputTokens || 0) + (tab.expertOutputTokens || 0);
  const ctxLimit = 128000;
  const localPct = Math.min(100, Math.round((tab.inputTokens || 0) / ctxLimit * 100));
  const expertPct = Math.min(100, Math.round((tab.expertInputTokens || 0) / ctxLimit * 100));
  const localCtxCls = localPct >= 80 ? 'danger' : localPct >= 50 ? 'warn' : '';
  const tokStr = (n) => n >= 1000 ? (n/1000).toFixed(1)+'k' : String(n);

  const tokenBoxHtml = localTok > 0 || expertTok > 0 || isActivelyRunning ? `
    <div class="token-box" title="Local LLM: ${(tab.inputTokens||0).toLocaleString()} in / ${(tab.outputTokens||0).toLocaleString()} out&#10;Expert LLM (Claude): ${(tab.expertInputTokens||0).toLocaleString()} in / ${(tab.expertOutputTokens||0).toLocaleString()} out">
      <div class="token-row">
        <span class="tk-label">🖥 Local</span>
        <span class="tk-val">${tokStr(localTok)}</span>
        <div class="ctx-bar"><div class="ctx-fill ${localCtxCls}" style="width:${localPct}%"></div></div>
        <span style="font-size:9px;color:var(--text-dim)">${localPct}%</span>
      </div>
      <div class="token-row expert">
        <span class="tk-label">☁ Expert</span>
        <span class="tk-val">${tokStr(expertTok)}</span>
        <div class="ctx-bar"><div class="ctx-fill" style="width:${expertPct}%"></div></div>
      </div>
    </div>` : '';

  // Spinner only when actively computing — hidden during approval waits
  const busySpinnerHtml = isActivelyRunning ? '<div class="busy-spinner" title="Model is thinking..."></div>' : '';

  // Dual timer box — shown during running AND approval waits
  const timerBoxHtml = showTimers ? `
    <div class="timer-box">
      <div class="timer-row"><span class="t-label">⏱ Step</span><span class="t-val" id="timer-step-${tab.id}">00:00.00</span></div>
      <div class="timer-row task"><span class="t-label">⏳ Total</span><span class="t-val" id="timer-task-${tab.id}">00:00.00</span></div>
    </div>` : '';

  const stopBtnHtml = isActivelyRunning
    ? `<button class="btn-stop" onclick="stopPipeline('${tab.id}')" title="Stop this pipeline">⛔ Stop</button>`
    : '';

  const statusBoxHtml = `
    <div class="token-box" style="min-width:120px;align-items:center;text-align:center">
      <div style="font-size:9px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:.4px;width:100%;text-align:center">Pipeline Status</div>
      <div class="status-pill ${tab.status}" style="font-size:10px;margin-top:1px">${tab.status.replace(/_/g, ' ')}</div>
    </div>`;

  const inputBoxHtml = `
    <div class="token-box" style="min-width:130px">
      <div style="font-size:9px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:.4px">Pipeline Input: <span style="color:var(--text);font-weight:400;text-transform:none">${tab.inputMode}</span></div>
      <div style="font-size:9px;font-weight:600;color:var(--text-dim);text-transform:uppercase;letter-spacing:.4px;display:flex;align-items:center;gap:3px;margin-top:1px">
        <span>Session:</span><code style="font-size:9px;font-family:var(--font-mono);color:var(--text);text-transform:none;letter-spacing:0;font-weight:400">${esc(tab.id.slice(0,8))}</code>
        <button id="copy-sid-${tab.id}" onclick="copySessionId('${esc(tab.id)}')" title="Copy session ID"
          style="background:none;border:none;cursor:pointer;color:var(--text-dim);font-size:11px;padding:0 1px;line-height:1">⧉</button>
        <button onclick="saveSessionSnapshot('${esc(tab.id)}')" title="Save session snapshot"
          style="background:none;border:none;cursor:pointer;color:var(--text-dim);font-size:11px;padding:0 1px;line-height:1">💾</button>
      </div>
    </div>`;

  container.innerHTML = `
    <div class="pipeline-header">
      <div class="pipeline-title">${esc(tab.label)}</div>
      ${tab.readonly ? '<div style="color:var(--text-dim);font-size:10px;padding:2px 8px;border:1px solid var(--border);border-radius:4px">read-only · from history</div>' : ''}
      ${statusBoxHtml}
      ${tokenBoxHtml}
      ${timerBoxHtml}
      ${busySpinnerHtml}
      ${inputBoxHtml}
      ${stopBtnHtml}
    </div>
    <div class="stages-wrap"><div class="stages">${stagesHtml}</div></div>
    ${scoreHtml}
    ${approvalHtml}
    ${planApprovalHtml}
    ${renderFileApprovalPanel(tab)}
    <div class="log-wrap">
      <div class="log-header" id="log-hdr-${tab.id}">
        Live Log — ${tab.logEvents.length} events
        <div style="display:flex;gap:6px;align-items:center">
          <button class="btn-log-copy" id="copy-top-${tab.id}" onclick="copyLog('${tab.id}','copy-top-${tab.id}')" title="Copy all log to clipboard">⎘ Copy</button>
          <button class="btn-log-clear" onclick="clearLog('${tab.id}')">Clear</button>
        </div>
      </div>
      <div class="log-body" id="log-${tab.id}">${logHtml}</div>
      <div style="padding:4px 8px;border-top:1px solid var(--border);display:flex;justify-content:flex-end">
        <button class="btn-log-copy" id="copy-bot-${tab.id}" onclick="copyLog('${tab.id}','copy-bot-${tab.id}')" title="Copy all log to clipboard">⎘ Copy</button>
      </div>
    </div>`;

  const logEl = document.getElementById(`log-${tab.id}`);
  if (logEl) logEl.scrollTop = logEl.scrollHeight;
}

async function stopPipeline(pid) {
  if (!confirm('Stop this pipeline? The current task will be abandoned.')) return;
  try {
    const res = await fetch(`${API}/pipeline/${pid}/stop`, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}'});
    if (!res.ok) { alert(`Stop failed: ${await res.text()}`); return; }
    const tab = state.tabs.find(t => t.id === pid);
    if (tab) {
      if (tab.sse) { tab.sse.close(); tab.sse = null; }
      tab.status = 'error';
      stopStageTimer(pid);
      stopTaskTimer(pid);
    }
    renderTabs(); renderPanel();
  } catch (e) { alert(`Stop failed: ${e.message}`); }
}

function copyLog(tabId, btnId) {
  const tab = state.tabs.find(t => t.id === tabId);
  if (!tab) return;
  const text = tab.logEvents.join('\n');
  navigator.clipboard.writeText(text).then(() => {
    const btn = document.getElementById(btnId);
    if (!btn) return;
    const orig = btn.textContent;
    btn.textContent = '✓ Copied';
    btn.classList.add('copied');
    setTimeout(() => { btn.textContent = orig; btn.classList.remove('copied'); }, 2000);
  }).catch(() => {
    // Fallback for browsers that don't support clipboard API
    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
  });
}

function clearLog(tabId) {
  const tab = state.tabs.find(t => t.id === tabId);
  if (tab) tab.logEvents = [];
  renderPanel();
}

function inferDoneStages(events) {
  const done = new Set();
  // Map each stage key to the exact substring(s) that appear in its completion log line
  const DONE_SIGNALS = {
    'input_router':           ['mode='],
    'parser':                 ['waiting for user approval'],
    'requirements_approval':  ['approved — proceeding'],
    'feasibility_scanner':    ['feasible, '],        // "2 feasible, 0 blocked"
    'task_planner':           ['repos assigned:'],
    'planning_approval':      ['plan approved —', 'plan feedback received'],
    'code_worker':            ['done —'],
    'checkstyle_after_code':  ['ALL CLEAN', 'already running'],
    'test_agent':             ['PASSED', 'FAILED'],   // either outcome = completed
    'checkstyle_after_tests': ['ALL CLEAN', 'already running'],
    'overseer':               ['quality gate PASSED', 'score=', 'escalating'],
    'coverage_checker':       ['done — proceeding'],
    'code_reviewer':          ['MUST,', 'no diffs to review'],
    'review_implementer':     ['review_implementer: done'],
    'checkstyle_after_review':['ALL CLEAN', 'already running'],
    'final_gate':             ['BUILD SUCCESS', 'all builds passed', 'escalating to user'],
  };

  for (const e of events) {
    for (const s of STAGES) {
      // Check if this log line belongs to this stage
      const matchesKey = s.keys.some(k =>
        e.includes(k + ':') || e.includes(k + '[') ||
        e.includes('[' + k + ']') || e.startsWith('[' + k + ']')
      );
      if (!matchesKey) continue;

      const signals = DONE_SIGNALS[s.key] || [];
      if (signals.some(sig => e.includes(sig))) {
        done.add(s.key);
      }
    }
  }
  return done;
}

function esc(str) {
  return String(str).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}
function ts() {
  return new Date().toTimeString().slice(0,8);
}

// ── Stage timer ───────────────────────────────────────────────────────────────
const _stageTimers = {}; // pid → { start: Date, interval: id }
// Total timer = accumulated elapsed ms across all completed stages
const _taskAccum   = {}; // pid → { accumulated_ms: number, stage_start: number, interval: id }

function _fmtMs(ms) {
  const mins = String(Math.floor(ms / 60000)).padStart(2, '0');
  const secs = String(Math.floor((ms % 60000) / 1000)).padStart(2, '0');
  const csec = String(Math.floor((ms % 1000) / 10)).padStart(2, '0');
  return `${mins}:${secs}.${csec}`;
}

function startStageTimer(pid) {
  // Record elapsed time of previous stage into accumulator before resetting
  if (_taskAccum[pid] && _taskAccum[pid].stage_start) {
    _taskAccum[pid].accumulated_ms += Date.now() - _taskAccum[pid].stage_start;
  }
  // Reset stage timer
  stopStageTimer(pid);
  const now = Date.now();
  _stageTimers[pid] = { start: now, interval: null };
  _stageTimers[pid].interval = setInterval(() => {
    const el = document.getElementById(`timer-step-${pid}`);
    if (el && _stageTimers[pid]) el.textContent = _fmtMs(Date.now() - _stageTimers[pid].start);
  }, 50);
  // Update accumulator stage_start for running total
  if (_taskAccum[pid]) _taskAccum[pid].stage_start = now;
}

function stopStageTimer(pid) {
  if (_stageTimers[pid]?.interval) {
    clearInterval(_stageTimers[pid].interval);
    delete _stageTimers[pid];
  }
}

function startTaskTimer(pid) {
  if (_taskAccum[pid]) return;
  _taskAccum[pid] = { accumulated_ms: 0, stage_start: Date.now(), interval: null };
  _taskAccum[pid].interval = setInterval(() => {
    const el = document.getElementById(`timer-task-${pid}`);
    if (!el || !_taskAccum[pid]) return;
    const total = _taskAccum[pid].accumulated_ms +
                  (Date.now() - (_taskAccum[pid].stage_start || Date.now()));
    el.textContent = _fmtMs(total);
  }, 50);
}

function stopTaskTimer(pid) {
  if (_taskAccum[pid]) {
    if (_taskAccum[pid].stage_start) {
      _taskAccum[pid].accumulated_ms += Date.now() - _taskAccum[pid].stage_start;
      _taskAccum[pid].stage_start = null;
    }
    if (_taskAccum[pid].interval) {
      clearInterval(_taskAccum[pid].interval);
      _taskAccum[pid].interval = null;
    }
    const el = document.getElementById(`timer-task-${pid}`);
    if (el) el.textContent = _fmtMs(_taskAccum[pid].accumulated_ms);
    // Persist final timer value to backend metadata
    const totalMs = _taskAccum[pid].accumulated_ms;
    fetch(`${API}/pipeline/${pid}/snapshot`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({total_elapsed_ms: totalMs}),
    }).catch(() => {});
  }
}

// Listen for OAuth callback success from the popup window
window.addEventListener('message', e => {
  if (e.data?.type === 'mcp-auth-success' && e.data?.server) {
    // Auto-retest the server that just authenticated
    setTimeout(() => testMcpServer(e.data.server), 500);
  }
});

// ── MCP Panel ─────────────────────────────────────────────────────────────────
let mcpPanelOpen = false;
let _mcpServersCache = [];  // keep a copy for edit lookups
let _mcpStatusCache = {};  // name → {status, tool_count, tools, error} — survives re-renders

function _updateMcpBtnCount() {
  const span = document.getElementById('mcp-btn-count');
  if (!span) return;
  const total = _mcpServersCache.length;
  if (!total) { span.textContent = ''; return; }
  const testedCount = Object.keys(_mcpStatusCache).length;
  const live = testedCount ? Object.values(_mcpStatusCache).filter(s => s.status === 'live').length : 0;
  span.textContent = `${live}/${total} active`;
}

function toggleMcpPanel() {
  mcpPanelOpen = !mcpPanelOpen;
  const panel = document.getElementById('mcp-panel');
  panel.classList.toggle('open', mcpPanelOpen);
  if (mcpPanelOpen) {
    // Close other panels
    document.getElementById('settings-panel').classList.remove('open');
    settingsOpen = false;
    document.getElementById('history-panel').classList.remove('open');
    historyOpen = false;
    document.getElementById('appconfig-panel').classList.remove('open');
    _appconfigOpen = false;
    renderMcpServers();
  }
}

function closeMcpPanel() {
  mcpPanelOpen = false;
  document.getElementById('mcp-panel').classList.remove('open');
}

// ── MCP Server Management ─────────────────────────────────────────────────────
async function renderMcpServers() {
  const container = document.getElementById('settings-mcp-servers');
  if (!container) return;
  container.innerHTML = '<div style="font-size:11px;color:var(--text-dim)">Loading...</div>';
  try {
    const res = await fetch(`${API}/mcp-servers`);
    const servers = await res.json();
    _mcpServersCache = servers;  // cache for edit lookups
    container.innerHTML = (servers.length ? `
      <div style="display:flex;justify-content:flex-end;margin-bottom:4px">
        <button onclick="testAllMcpServers()"
          style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:4px;padding:2px 8px;font-size:10px;cursor:pointer">
          🔌 Test All
        </button>
      </div>` + servers.map(s => {
        const transport = s.transport || 'stdio';
        const cmdStr = transport === 'http' ? s.url : `${s.command||''} ${(s.args||[]).join(' ')}`.trim();
        return `
      <div id="mcp-row-${esc(s.name)}" style="display:flex;flex-direction:column;gap:2px;padding:7px 0;border-bottom:1px solid var(--border)">
        <div style="display:flex;align-items:center;gap:8px">
          <span id="mcp-status-${esc(s.name)}" style="font-size:10px;color:var(--text-dim)">⬤</span>
          <span style="font-size:11px;font-weight:600;color:var(--text);flex:1">${esc(s.name)}</span>
          <span style="font-size:9px;color:var(--text-dim);background:var(--surface2);border-radius:3px;padding:1px 5px">${transport}</span>
          <button onclick="testMcpServer('${esc(s.name)}')"
            style="background:none;border:1px solid var(--border);color:var(--text-dim);border-radius:4px;padding:2px 6px;font-size:9px;cursor:pointer"
            title="Test connectivity">Test</button>
          <button onclick="editMcpServer('${esc(s.name)}')"
            style="background:none;border:1px solid var(--accent);color:var(--accent);border-radius:4px;padding:2px 6px;font-size:9px;cursor:pointer"
            title="Edit config">Edit</button>
          <label style="display:flex;align-items:center;gap:4px;cursor:pointer;flex-shrink:0">
            <input type="checkbox" ${s.enabled?'checked':''} onchange="toggleMcpServer('${esc(s.name)}',this.checked)"
              style="accent-color:var(--success);width:14px;height:14px" />
            <span style="font-size:10px;color:${s.enabled?'var(--success)':'var(--text-dim)'}">${s.enabled?'Active':'Off'}</span>
          </label>
          <button onclick="removeMcpServer('${esc(s.name)}')"
            style="background:none;border:none;color:var(--text-dim);cursor:pointer;font-size:14px;padding:0 2px"
            title="Remove">&times;</button>
        </div>
        <div style="font-size:10px;color:var(--text-dim);font-family:var(--font-mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap"
          title="${esc(cmdStr)}">${esc(cmdStr)}</div>
        <div id="mcp-tools-${esc(s.name)}" style="font-size:10px;color:var(--text-dim)"></div>
      </div>`;
      }).join('') : '<div style="font-size:11px;color:var(--text-dim)">No MCP servers configured.</div>') + `
    <div style="margin-top:12px">
      <div style="font-size:11px;font-weight:600;color:var(--text-dim);margin-bottom:6px">Add MCP Server</div>
      <div style="display:flex;gap:6px;margin-bottom:6px">
        <button id="mcp-add-tab-http" onclick="switchMcpAddTab('http')"
          style="flex:1;padding:5px;font-size:11px;border:1px solid var(--accent);border-radius:4px;cursor:pointer;background:var(--accent);color:#fff">HTTP URL</button>
        <button id="mcp-add-tab-stdio" onclick="switchMcpAddTab('stdio')"
          style="flex:1;padding:5px;font-size:11px;border:1px solid var(--border);border-radius:4px;cursor:pointer;background:var(--surface);color:var(--text-dim)">stdio</button>
        <button id="mcp-add-tab-json" onclick="switchMcpAddTab('json')"
          style="flex:1;padding:5px;font-size:11px;border:1px solid var(--border);border-radius:4px;cursor:pointer;background:var(--surface);color:var(--text-dim)">JSON</button>
        <button id="mcp-add-tab-claude" onclick="switchMcpAddTab('claude')"
          style="flex:1;padding:5px;font-size:11px;border:1px solid var(--border);border-radius:4px;cursor:pointer;background:var(--surface);color:var(--text-dim)">Claude CLI</button>
      </div>
      <div id="mcp-add-http" style="display:flex;flex-direction:column;gap:4px">
        <input type="text" id="add-mcp-name" placeholder="Name (optional — auto-derived if blank)"
          style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:11px;width:100%" />
        <input type="text" id="add-mcp-url" placeholder="https://mcp.jira.tools.sap/mcp"
          style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:11px;font-family:var(--font-mono);width:100%"
          onkeydown="if(event.key==='Enter')addMcpServer()" />
        <div style="font-size:10px;color:var(--text-dim)">Example: <code style="font-family:var(--font-mono)">https://mcp.jira.tools.sap/mcp</code></div>
      </div>
      <div id="mcp-add-stdio" style="display:none;flex-direction:column;gap:4px">
        <input type="text" id="add-mcp-name-stdio" placeholder="Name (optional — auto-derived if blank)"
          style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:11px;width:100%" />
        <input type="text" id="add-mcp-cmd" placeholder="uvx mcp-filesystem ~/nexusdev"
          style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:11px;font-family:var(--font-mono);width:100%"
          onkeydown="if(event.key==='Enter')addMcpServer()" />
        <div style="font-size:10px;color:var(--text-dim)">Example: <code style="font-family:var(--font-mono)">uvx mcp-filesystem ~/nexusdev</code></div>
      </div>
      <div id="mcp-add-json" style="display:none;flex-direction:column;gap:4px">
        <textarea id="add-mcp-json" rows="6"
          style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:10px;font-family:var(--font-mono);width:100%;resize:vertical"
          placeholder='{"name":"sap-jira","transport":"http","url":"https://mcp.jira.tools.sap/mcp","headers":{"Authorization":"Bearer TOKEN"}}

Or OpenCode outer-key format:
{"io.github.cap-js/mcp-server":{"type":"local","command":["npx","-y","@cap-js/mcp-server@0.0.5"]}}'></textarea>
        <div style="font-size:10px;color:var(--text-dim)">
          Paste raw JSON config. Fields: <code style="font-family:var(--font-mono)">name</code>,
          <code style="font-family:var(--font-mono)">transport</code> (http|stdio),
          <code style="font-family:var(--font-mono)">url</code> or
          <code style="font-family:var(--font-mono)">command</code>+<code style="font-family:var(--font-mono)">args</code>,
          <code style="font-family:var(--font-mono)">headers</code>, <code style="font-family:var(--font-mono)">env</code>
        </div>
      </div>
      <div id="mcp-add-claude" style="display:none;flex-direction:column;gap:4px">
        <textarea id="add-mcp-claude" rows="4"
          style="background:var(--bg);border:1px solid var(--border);border-radius:5px;padding:5px 8px;color:var(--text);font-size:10px;font-family:var(--font-mono);width:100%;resize:vertical"
          placeholder="claude mcp add sap-jira --scope user --transport http https://mcp.jira.tools.sap/mcp

claude mcp add cap --scope user --transport stdio -- npx -y @cap-js/mcp-server@0.0.5"></textarea>
        <div style="font-size:10px;color:var(--text-dim)">
          Paste a <code style="font-family:var(--font-mono)">claude mcp add &lt;name&gt; [--transport stdio|http] -- &lt;command&gt; [args...]</code> command.
          Flags <code style="font-family:var(--font-mono)">--scope</code>, <code style="font-family:var(--font-mono)">--env</code> are ignored.
        </div>
      </div>
      <button onclick="addMcpServer()"
        style="margin-top:6px;background:var(--accent);color:#fff;border:none;border-radius:5px;padding:6px;cursor:pointer;font-size:11px;width:100%">+ Add Server</button>
    </div>`;
    _applyMcpStatusCache();  // restore test results that survived the re-render
    _updateMcpBtnCount();
  } catch (e) {
    container.innerHTML = `<div style="font-size:11px;color:var(--error)">Failed to load MCP servers</div>`;
  }
}

function _applyMcpStatusCache() {
  Object.entries(_mcpStatusCache).forEach(([name, s]) => {
    const statusEl = document.getElementById(`mcp-status-${name}`);
    const toolsEl = document.getElementById(`mcp-tools-${name}`);
    if (statusEl) {
      statusEl.style.color = s.status === 'live' ? 'var(--success)'
                            : s.status === 'disabled' ? 'var(--text-dim)' : 'var(--error)';
      statusEl.textContent = '⬤';
    }
    if (toolsEl) {
      let text = '';
      if (s.status === 'live') {
        const age = s.last_checked ? ` · checked ${new Date(s.last_checked).toLocaleTimeString()}` : '';
        text = `✓ live — ${s.tool_count} tool(s): ${s.tools.slice(0,5).join(', ')}${s.tools.length>5?'…':''}${age}`;
      } else if (s.status === 'disabled') {
        text = 'disabled';
      } else {
        text = `✗ unreachable${s.error ? ' — ' + s.error : ''}${s.auto_disabled ? ' (auto-disabled)' : ''}`;
      }
      const serverConf = _mcpServersCache.find(c => c.name === name);
      const needsAuth = s.status !== 'live' && serverConf?.transport === 'http';
      if (needsAuth) {
        toolsEl.innerHTML = `<span style="color:var(--error)">${esc(text)}</span>
          <div style="margin-top:4px">
            <button onclick="openMcpAuthUrl('${esc(name)}')" style="background:var(--accent);border:none;color:#fff;border-radius:4px;padding:3px 10px;font-size:10px;cursor:pointer">🔑 Authenticate via Browser</button>
          </div>`;
      } else {
        toolsEl.textContent = text;
      }
    }
  });
  _updateMcpBtnCount();
}

async function testMcpServer(name) {
  const statusEl = document.getElementById(`mcp-status-${name}`);
  const toolsEl = document.getElementById(`mcp-tools-${name}`);
  if (statusEl) { statusEl.style.color = 'var(--warn)'; statusEl.textContent = '⬤'; }
  if (toolsEl) toolsEl.textContent = 'Testing...';
  try {
    // Single-server endpoint — does NOT affect other servers
    const res = await fetch(`${API}/mcp-servers/test?name=${encodeURIComponent(name)}`);
    let s;
    const contentType = res.headers.get('content-type') || '';
    if (contentType.includes('application/json')) {
      s = await res.json();
    } else {
      // Non-JSON response (e.g., 500 HTML error page) — treat as unreachable
      const text = await res.text();
      s = { name, status: 'unreachable', tools: [], tool_count: 0,
            error: `HTTP ${res.status}: ${text.slice(0, 100)}`, auto_disabled: true };
    }
    _mcpStatusCache[name] = s;
    _applyMcpStatusCache();
    if (s.status === 'live') renderMcpServers();
    else renderMcpServers();  // refresh to show auth button for unreachable
  } catch (e) {
    if (toolsEl) toolsEl.textContent = `Error: ${e.message}`;
    // Still render so auth button appears
    _mcpStatusCache[name] = { name, status: 'unreachable', tools: [], tool_count: 0,
                              error: e.message, auto_disabled: true };
    _applyMcpStatusCache();
    renderMcpServers();
  }
}

async function testAllMcpServers() {
  // Show "Testing..." on all servers immediately so user sees activity
  _mcpServersCache.forEach(s => {
    const statusEl = document.getElementById(`mcp-status-${s.name}`);
    const toolsEl = document.getElementById(`mcp-tools-${s.name}`);
    if (statusEl) { statusEl.style.color = 'var(--warn)'; statusEl.textContent = '⬤'; }
    if (toolsEl) toolsEl.textContent = 'Testing...';
  });
  try {
    const res = await fetch(`${API}/mcp-servers/status?force=true`);
    const statuses = await res.json();
    statuses.forEach(s => { _mcpStatusCache[s.name] = s; });
    _applyMcpStatusCache();
    renderMcpServers();
  } catch (e) { alert(`Status check failed: ${e.message}`); }
}

async function setMcpToken(name) {
  const inputEl = document.getElementById(`token-input-${name}`);
  if (!inputEl) return;
  const token = inputEl.value.trim();
  if (!token) { alert('Please enter a token'); return; }
  const bearerValue = token.startsWith('Bearer ') ? token : `Bearer ${token}`;
  try {
    await fetch(`${API}/mcp-servers`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'update_headers', name, headers: {Authorization: bearerValue}}),
    });
    // Auto-retest after updating token
    await testMcpServer(name);
  } catch (e) { alert(`Token update failed: ${e.message}`); }
}

async function openMcpAuthUrl(name) {
  const toolsEl = document.getElementById(`mcp-tools-${name}`);
  try {
    if (toolsEl) toolsEl.textContent = 'Fetching auth URL...';
    const r = await fetch(`${API}/mcp-servers/${encodeURIComponent(name)}/auth-url`);
    const data = await r.json();
    if (data.error) {
      if (toolsEl) toolsEl.textContent = `Auth URL error: ${data.error}`;
      return;
    }
    if (data.auth_url) {
      if (toolsEl) toolsEl.textContent = `Opening auth window... complete auth in the browser tab, then click Test.`;
      window.open(data.auth_url, '_blank');
    } else {
      const hint = data.www_authenticate ? `\nWWW-Authenticate: ${data.www_authenticate}` : '';
      alert(`Could not detect auth URL for ${name}.${hint}\nPaste your token manually via Edit.`);
      if (toolsEl) toolsEl.textContent = `No auth URL detected — check mcpDebug.log`;
    }
  } catch (e) {
    if (toolsEl) toolsEl.textContent = `Auth URL fetch failed: ${e.message}`;
  }
}

let _mcpAddTab = 'http';
function switchMcpAddTab(tab) {
  _mcpAddTab = tab;
  ['http','stdio','json','claude'].forEach(t => {
    const div = document.getElementById(`mcp-add-${t}`);
    if (div) div.style.display = t === tab ? 'flex' : 'none';
    const btn = document.getElementById(`mcp-add-tab-${t}`);
    if (btn) {
      btn.style.background = t === tab ? 'var(--accent)' : 'var(--surface)';
      btn.style.color = t === tab ? '#fff' : 'var(--text-dim)';
      btn.style.borderColor = t === tab ? 'var(--accent)' : 'var(--border)';
    }
  });
}

function editMcpServer(name) {
  const server = _mcpServersCache.find(s => s.name === name);
  if (!server) { alert('Server not found — refresh the panel and try again'); return; }

  switchMcpAddTab('json');
  const ta = document.getElementById('add-mcp-json');
  if (!ta) return;
  ta.value = JSON.stringify(server, null, 2);
  ta.scrollIntoView({behavior: 'smooth', block: 'nearest'});
  ta.focus();

  // Change button to "Save Changes" to signal edit mode
  const addBtn = document.querySelector('#mcp-panel button[onclick="addMcpServer()"]');
  if (addBtn) {
    addBtn.textContent = '💾 Save Changes';
    addBtn.style.background = 'var(--success)';
    // Reset back to Add mode when user switches tab or clears textarea
    const resetBtn = () => {
      addBtn.textContent = '+ Add Server';
      addBtn.style.background = 'var(--accent)';
      ta.removeEventListener('input', resetOnClear);
    };
    const resetOnClear = () => { if (!ta.value.trim()) resetBtn(); };
    ta.addEventListener('input', resetOnClear);
  }
}

async function addMcpServer() {
  try {
    let body;
    if (_mcpAddTab === 'claude') {
      const raw = (document.getElementById('add-mcp-claude')?.value || '').trim();
      if (!raw) { alert('Please enter a claude mcp add command'); return; }
      if (!raw.startsWith('claude mcp add')) { alert('Expected: claude mcp add <name> [--transport http|stdio] <url_or_-- cmd>'); return; }
      const tokens = raw.match(/(?:[^\s"']+|"[^"]*"|'[^']*')+/g) || [];
      // [0]=claude [1]=mcp [2]=add [3]=<name> ...flags... [-- <cmd> [args...] | <url>]
      const name = tokens[3];
      if (!name || name.startsWith('-')) { alert('Could not parse server name — expected: claude mcp add <name> ...'); return; }
      let transport = 'stdio', cmdTokens = [], url = '', seenDash = false;
      for (let i = 4; i < tokens.length; i++) {
        if (seenDash) { cmdTokens.push(tokens[i]); continue; }
        if (tokens[i] === '--') { seenDash = true; continue; }
        if (tokens[i] === '--transport' && tokens[i+1]) { transport = tokens[++i]; continue; }
        if (tokens[i].startsWith('--transport=')) { transport = tokens[i].split('=')[1]; continue; }
        if (tokens[i].startsWith('--')) { if (!tokens[i].includes('=')) i++; continue; } // skip --scope user etc
        // Bare positional arg — URL for HTTP, ignored for stdio (cmd comes after --)
        if (tokens[i].startsWith('http://') || tokens[i].startsWith('https://')) { url = tokens[i]; continue; }
      }
      if (transport === 'http' || transport === 'sse') {
        if (!url) { alert('No URL found — expected: claude mcp add <name> --transport http <url>'); return; }
        body = { action: 'add', url, name, transport: 'http' };
      } else {
        if (!cmdTokens.length) { alert('No command found — add " -- npx ..." after the flags'); return; }
        body = { action: 'add', name, transport, command: cmdTokens[0], args: cmdTokens.slice(1) };
      }

    } else if (_mcpAddTab === 'json') {
      const raw = (document.getElementById('add-mcp-json')?.value || '').trim();
      if (!raw) { alert('Please enter a JSON config'); return; }
      let cfg;
      try { cfg = JSON.parse(raw); } catch (e) { alert(`Invalid JSON: ${e.message}`); return; }
      // OpenCode outer-key format: {"io.github.cap-js/mcp-server": {"type":"local","command":[...]}}
      const keys = Object.keys(cfg);
      if (keys.length === 1 && typeof cfg[keys[0]] === 'object' && !cfg[keys[0]].name && !cfg.type && !cfg.command) {
        const outerName = keys[0].split('/').pop().split('@')[0];
        cfg = { ...cfg[keys[0]], name: cfg[keys[0]].name || outerName };
      }
      if (!cfg.name) { alert('JSON config must include a "name" field'); return; }
      // edit mode — remove existing entry first
      if (_mcpServersCache.find(s => s.name === cfg.name)) {
        await fetch(`${API}/mcp-servers`, {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({action: 'remove', name: cfg.name}),
        });
      }
      body = {action: 'add', ...cfg};
    } else if (_mcpAddTab === 'http') {
      const url = (document.getElementById('add-mcp-url')?.value || '').trim();
      const name = (document.getElementById('add-mcp-name')?.value || '').trim();
      if (!url) { alert('Please enter an HTTP URL'); return; }
      body = {action: 'add', url, ...(name && {name})};
    } else {
      const cmd = (document.getElementById('add-mcp-cmd')?.value || '').trim();
      const name = (document.getElementById('add-mcp-name-stdio')?.value || '').trim();
      if (!cmd) { alert('Please enter a command'); return; }
      body = {action: 'add', command: cmd, ...(name && {name})};
    }
    const res = await fetch(`${API}/mcp-servers`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    const data = await res.json();
    if (!res.ok) { alert(`Add failed: ${data.detail || JSON.stringify(data)}`); return; }
    ['add-mcp-url','add-mcp-name','add-mcp-cmd','add-mcp-name-stdio','add-mcp-json','add-mcp-claude'].forEach(id => {
      const el = document.getElementById(id); if (el) el.value = '';
    });
    const addBtn = document.querySelector('#mcp-panel button[onclick="addMcpServer()"]');
    if (addBtn) { addBtn.textContent = '+ Add Server'; addBtn.style.background = 'var(--accent)'; }
    // Render first so the new server row exists in DOM, then auto-test it
    await renderMcpServers();
    if (data.added) {
      // Server starts disabled — auto-test immediately; enabled only if it passes
      testMcpServer(data.added);
    }
  } catch (e) { alert(`Add failed: ${e.message}`); }
}

async function removeMcpServer(name) {
  if (!confirm(`Remove MCP server "${name}"?`)) return;
  try {
    await fetch(`${API}/mcp-servers`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'remove', name}),
    });
    delete _mcpStatusCache[name];
    renderMcpServers();
  } catch (e) { alert(`Remove failed: ${e.message}`); }
}

async function toggleMcpServer(name, enabled) {
  try {
    await fetch(`${API}/mcp-servers`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({action: 'toggle', name, enabled}),
    });
    // If re-enabling, clear cached unreachable status so it shows as unknown until next test
    if (enabled && _mcpStatusCache[name]?.status === 'unreachable') {
      delete _mcpStatusCache[name];
    }
    renderMcpServers();
  } catch (e) { alert(`Toggle failed: ${e.message}`); }
}

function toggleHistory() {
  historyOpen = !historyOpen;
  const panel = document.getElementById('history-panel');
  panel.classList.toggle('open', historyOpen);
  if (historyOpen) {
    historyOffset = 0;
    _historySearchTerm = '';
    const inp = document.getElementById('history-search-input');
    if (inp) { inp.value = ''; inp.focus(); }
    loadHistory(true);
  }
}

function onHistorySearch() {
  const val = document.getElementById('history-search-input')?.value?.trim() || '';
  clearTimeout(_historySearchTimer);
  _historySearchTimer = setTimeout(() => {
    _historySearchTerm = val;
    historyOffset = 0;
    loadHistory(true);
  }, 300);  // 300ms debounce
}

async function loadHistory(reset = false) {
  if (reset) historyOffset = 0;
  try {
    const params = new URLSearchParams({
      limit: HISTORY_PAGE,
      offset: historyOffset,
    });
    if (_historySearchTerm) params.set('q', _historySearchTerm);
    const res = await fetch(`${API}/sessions?${params}`);
    if (!res.ok) return;
    const sessions = await res.json();
    renderHistory(sessions, reset);
    historyOffset += sessions.length;
    document.getElementById('history-load-more').style.display =
      sessions.length === HISTORY_PAGE ? 'block' : 'none';
  } catch {
    document.getElementById('history-list').innerHTML =
      '<div class="history-empty">Could not load history — is the server running?</div>';
  }
}

function loadMoreHistory() { loadHistory(false); }

function renderHistory(sessions, reset) {
  const list = document.getElementById('history-list');
  if (reset) list.innerHTML = '';

  if (sessions.length === 0 && reset) {
    const msg = _historySearchTerm
      ? `No sessions matching "<strong>${esc(_historySearchTerm)}</strong>"`
      : 'No past sessions yet.<br>Completed pipelines appear here.';
    list.innerHTML = `<div class="history-empty">${msg}</div>`;
    return;
  }

  // Highlight matching text in labels when searching
  const hlLabel = (label) => {
    if (!_historySearchTerm) return esc(label.substring(0, 35));
    const idx = label.toLowerCase().indexOf(_historySearchTerm.toLowerCase());
    if (idx < 0) return esc(label.substring(0, 35));
    const before = esc(label.substring(0, idx));
    const match = esc(label.substring(idx, idx + _historySearchTerm.length));
    const after = esc(label.substring(idx + _historySearchTerm.length, 35));
    return `${before}<mark style="background:var(--warn);color:var(--bg);border-radius:2px">${match}</mark>${after}`;
  };

  sessions.forEach(s => {
    const score = s.quality_score != null ? `${Math.round(s.quality_score * 100)}%` : '—';
    const date = (s.finished_at || s.started_at || '').slice(0, 16).replace('T', ' ');
    const isResumable = s.status === 'awaiting_approval' || s.status === 'awaiting_plan_approval';
    const missingBadge = s.files_missing
      ? `<span style="color:var(--warn);font-size:9px;margin-left:4px" title="Session files missing from ~/.localagent/ — log and diffs unavailable">⚠ files missing</span>`
      : '';

    const item = document.createElement('div');
    item.className = `history-item ${s.status}`;
    item.innerHTML = `
      <div class="history-item-top">
        <span class="badge ${s.status}"></span>
        <span class="history-item-label" title="${esc(s.label)}">${hlLabel(s.label)}</span>
        <span class="history-item-score">${score}</span>
        ${missingBadge}
      </div>
      <div class="history-item-meta">
        <span>${s.input_mode}</span>
        <span>${s.status.replace(/_/g, ' ')}</span>
        <span>${date}</span>
      </div>
      <div class="history-item-actions">
        ${isResumable
          ? `<button class="btn-session-resume" onclick="resumeHistorySession('${s.id}')">▶ Resume</button>`
          : `<button class="btn-session-open" onclick="openHistoryTab('${s.id}')">Open</button>`}
        <button class="btn-session-delete" onclick="deleteHistorySession('${s.id}', this)">Delete</button>
      </div>`;
    list.appendChild(item);
  });
}

async function openHistoryTab(sid) {
  // Check if already open as an active tab
  if (state.tabs.find(t => t.id === sid)) {
    setActiveTab(sid);
    toggleHistory();
    return;
  }
  try {
    const res = await fetch(`${API}/sessions/${sid}`);
    if (!res.ok) { alert('Session not found'); return; }
    const s = await res.json();

    addTab({
      id: s.id, label: s.label, inputMode: s.input_mode,
      status: s.status, score: s.quality_score,
      logEvents: s.log_events || [], activeStage: null,
      ticketData: s.ticket_data || {}, subtasks: s.subtasks || [],
      readonly: true,
    });
    setActiveTab(s.id);
    saveTabs();
    renderTabs();
    renderPanel();
    toggleHistory();
  } catch (e) { alert(`Failed to load session: ${e.message}`); }
}

async function resumeHistorySession(sid) {
  // Load from DB into active pipeline registry then reopen
  try {
    const res = await fetch(`${API}/sessions/${sid}`);
    if (!res.ok) { alert('Session not found'); return; }
    const s = await res.json();

    // Check if already live in active pipelines
    const liveRes = await fetch(`${API}/pipeline/${sid}`).catch(() => null);
    if (!liveRes || !liveRes.ok) {
      // Not live — inform user; server restart already restored awaiting_approval sessions
      alert(`Session ${sid} is not in the active registry.\nIf the server was restarted, awaiting_approval sessions are restored automatically.\nRefresh the page to see restored sessions.`);
      return;
    }

    addTab({
      id: s.id, label: s.label, inputMode: s.input_mode,
      status: 'awaiting_approval', score: null,
      logEvents: s.log_events || [], activeStage: null,
      ticketData: s.ticket_data || {}, subtasks: s.subtasks || [],
    });
    setActiveTab(s.id);
    saveTabs(); renderTabs(); renderPanel();
    toggleHistory();
  } catch (e) { alert(`Failed to resume session: ${e.message}`); }
}

async function deleteHistorySession(sid, btn) {
  if (!confirm('Remove this session from history?')) return;
  try {
    await fetch(`${API}/sessions/${sid}`, {method: 'DELETE'});
    btn.closest('.history-item').remove();
    // If open as a tab, mark readonly
    const tab = state.tabs.find(t => t.id === sid);
    if (tab) { tab.readonly = true; }
  } catch (e) { alert(`Delete failed: ${e.message}`); }
}
