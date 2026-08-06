 if needed"""
Landing page route — GET / returns the styled HTML landing page.
Extracted from main.py (was ~100 lines of inline HTML).
"""
from fastapi import APIRouter
from fastapi.responses import HTMLResponse

router = APIRouter(tags=["landing"])


@router.get("/", response_class=HTMLResponse)
async def root():
    return """<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>Agent Pipeline</title>
<link rel="icon" href="data:image/svg+xml,<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'><text y='.9em' font-size='90'>\U0001F680</text></svg>" />
<style>
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
:root{--bg:#0a0c14;--surface:#1e2130;--border:#2d3148;--accent:#5b6af0;--text:#e2e8f0;--text-dim:#64748b;--text-muted:#475569}
[data-theme="light"]{--bg:#f4f6fb;--surface:#ffffff;--border:#dde1ec;--accent:#4f5de8;--text:#1e2130;--text-dim:#6b7280;--text-muted:#94a3b8}
@media(prefers-color-scheme:light){[data-theme="system"]{--bg:#f4f6fb;--surface:#ffffff;--border:#dde1ec;--accent:#4f5de8;--text:#1e2130;--text-dim:#6b7280;--text-muted:#94a3b8}}
body{font-family:"72","72full",Arial,sans-serif;background:var(--bg);color:var(--text);min-height:100vh;overflow-x:hidden;display:flex;flex-direction:column;align-items:center;justify-content:center;transition:background .2s,color .2s}
body::before{content:'';position:fixed;inset:0;background-image:radial-gradient(circle,var(--border) 1px,transparent 1px);background-size:32px 32px;opacity:.5;pointer-events:none;z-index:0}
body::after{content:'';position:fixed;top:-200px;left:-200px;width:600px;height:600px;background:radial-gradient(circle,rgba(91,106,240,.10) 0%,transparent 70%);pointer-events:none;z-index:0}
.glow-br{position:fixed;bottom:-200px;right:-200px;width:600px;height:600px;background:radial-gradient(circle,rgba(139,92,246,.08) 0%,transparent 70%);pointer-events:none;z-index:0}
.page{position:relative;z-index:1;width:100%;max-width:900px;padding:48px 32px;display:flex;flex-direction:column;align-items:center;gap:48px}
.header{text-align:center;display:flex;flex-direction:column;align-items:center;gap:10px}
.logo-row{display:flex;align-items:center;gap:12px}
.logo-icon{font-size:36px}
.logo-text{font-size:32px;font-weight:700;letter-spacing:-.5px;background:linear-gradient(135deg,#818cf8 0%,#c084fc 100%);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.tagline{font-size:15px;color:var(--text-dim);font-weight:400}
.subtagline{font-size:12px;color:var(--text-muted)}
.llm-badges{display:flex;gap:8px;flex-wrap:wrap;justify-content:center;margin-top:4px}
.badge{font-size:11px;padding:3px 10px;border-radius:20px;border:1px solid;font-weight:500}
.badge.local{background:rgba(34,197,94,.08);border-color:rgba(34,197,94,.3);color:#4ade80}
.badge.cloud{background:rgba(139,92,246,.08);border-color:rgba(139,92,246,.3);color:#a78bfa}
.badge.router{background:rgba(251,191,36,.08);border-color:rgba(251,191,36,.3);color:#fbbf24}
.tiles{display:grid;grid-template-columns:repeat(2,1fr);gap:20px;width:100%}
.tile{display:flex;flex-direction:column;justify-content:space-between;background:var(--surface);border:1px solid var(--border);border-radius:14px;padding:28px 26px 22px;text-decoration:none;color:inherit;min-height:150px;transition:border-color .2s,box-shadow .2s,transform .2s,background .2s;position:relative;overflow:hidden}
.tile::before{content:'';position:absolute;inset:0;opacity:0;transition:opacity .2s;background:radial-gradient(circle at top left,rgba(91,106,240,.08),transparent 60%)}
.tile:hover{border-color:var(--accent);box-shadow:0 8px 32px rgba(91,106,240,.15);transform:translateY(-2px)}
.tile:hover::before{opacity:1}
.tile-top{display:flex;align-items:flex-start;justify-content:space-between}
.tile-icon{font-size:32px;line-height:1}
.tile-arrow{font-size:16px;color:var(--border);transition:color .2s,transform .2s}
.tile:hover .tile-arrow{color:var(--accent);transform:translate(2px,-2px)}
.tile-body{margin-top:20px}
.tile-title{font-size:15px;font-weight:600;color:var(--text);line-height:1.3}
.tile-sub{font-size:12px;color:var(--text-dim);margin-top:5px;line-height:1.5}
.tile.primary{border-color:rgba(129,140,248,.35)}
.tile.primary .tile-title{background:linear-gradient(135deg,#818cf8,#c084fc);-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}
.tile.muted{opacity:.75}
.tile.muted:hover{opacity:1}
.divider{width:100%;border:none;border-top:1px solid var(--border)}
.footer{font-size:11px;color:var(--text-muted);text-align:center}
.theme-btn{position:fixed;top:16px;right:16px;z-index:10;background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:7px 12px;cursor:pointer;font-size:13px;color:var(--text-dim);display:flex;align-items:center;gap:6px;transition:border-color .15s,color .15s}
.theme-btn:hover{border-color:var(--accent);color:var(--text)}
</style></head><body>
<div class="glow-br"></div>
<button class="theme-btn" onclick="cycleTheme()" id="theme-btn">🌙</button>
<div class="page">
  <div class="header">
    <div class="logo-row"><span class="logo-icon">⚡</span><span class="logo-text">Agent Pipeline</span></div>
    <div class="tagline">Hybrid LLM multi-agent coding pipeline</div>
    <div class="subtagline">Local + Cloud LLMs working together for token-optimized development</div>
    <div class="llm-badges">
      <span class="badge local">🖥 Qwen2.5-Coder · Local</span>
      <span class="badge local">🖥 Devstral · Local MLX</span>
      <span class="badge cloud">☁ Claude · Cloud</span>
      <span class="badge router">⚡ LiteLLM Router</span>
    </div>
  </div>
  <div class="tiles">
    <a class="tile primary" href="/ui/index.html">
      <div class="tile-top"><span class="tile-icon">🚀</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">Agentic Work Pipeline</div><div class="tile-sub">Start tasks, monitor agents, review plans and approve code changes</div></div>
    </a>
    <a class="tile" href="/docs">
      <div class="tile-top"><span class="tile-icon">📖</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">Swagger UI</div><div class="tile-sub">Interactive API explorer — try endpoints directly in the browser</div></div>
    </a>
    <a class="tile" href="/redoc">
      <div class="tile-top"><span class="tile-icon">📄</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">ReDoc</div><div class="tile-sub">Full API reference documentation with request and response schemas</div></div>
    </a>
    <a class="tile muted" href="/openapi.json">
      <div class="tile-top"><span class="tile-icon">🔧</span><span class="tile-arrow">↗</span></div>
      <div class="tile-body"><div class="tile-title">openapi.json</div><div class="tile-sub">Raw OpenAPI schema for tooling, code generation and integrations</div></div>
    </a>
  </div>
  <hr class="divider" />
  <div class="footer">Agent Pipeline · Hybrid LLM Orchestration · Running on <span id="base-url"></span></div>
</div>
<script>
const THEMES = ['dark','light','system'];
const ICONS  = {dark:'🌙', light:'☀️', system:'💻'};
let _t = localStorage.getItem('ap-landing-theme') || localStorage.getItem('theme') || 'dark';
function applyTheme(t) {
  _t = t;
  document.documentElement.setAttribute('data-theme', t);
  localStorage.setItem('ap-landing-theme', t);
  const btn = document.getElementById('theme-btn');
  if (btn) btn.textContent = ICONS[t];
}
function cycleTheme() { applyTheme(THEMES[(THEMES.indexOf(_t)+1)%THEMES.length]); }
applyTheme(_t);
document.getElementById("base-url").textContent = window.location.origin;
</script>
</body></html>"""