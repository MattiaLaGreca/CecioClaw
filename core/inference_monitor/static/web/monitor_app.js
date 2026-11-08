"use strict";

const $ = (id) => document.getElementById(id);
const SPRITE = "web/sprite.svg";
const icon = (name, cls = "st-icon") => `<svg class="${cls}" aria-hidden="true"><use href="${SPRITE}#i-${name}"/></svg>`;
const esc = (s) => String(s || "").replace(/[&<>"']/g, (c) => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]));
const fmt = (n, d = 0) => (n == null || Number.isNaN(n) ? "–" : Number(n).toLocaleString(undefined, {maximumFractionDigits: d, minimumFractionDigits: d}));
const gb = (b, d = 1) => (b == null ? "–" : fmt(b / (1024 * 1024 * 1024), d));

// Toast notifications
function toast(kind, title, text = "", ms = 3000) {
  const names = {info: "info", success: "check", warn: "warning", error: "error"};
  const el = document.createElement("div");
  el.className = `st-toast st-toast--${kind}`;
  el.innerHTML = `${icon(names[kind] || "info")}<div><div class="st-toast__title">${esc(title)}</div><div class="t-text">${esc(text)}</div></div>`;
  $("toasts").appendChild(el);
  setTimeout(() => el.remove(), ms);
}

// Theme
function setTheme(t) {
  document.documentElement.dataset.theme = t;
  localStorage.setItem("infmon.theme", t);
  $("theme-icon").setAttribute("href", `${SPRITE}#i-${t === "dark" ? "sun" : "moon"}`);
}
$("theme-btn").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
setTheme(localStorage.getItem("infmon.theme") || "dark");

// Navigation Tabs
let currentTab = "monitor";
const ALL_TABS = ["monitor", "playground", "sandboxes", "models", "runs", "system"];

function showTab(tab) {
  currentTab = tab;
  for (const b of document.querySelectorAll(".st-tab")) {
    b.setAttribute("aria-selected", String(b.dataset.tab === tab));
  }
  for (const v of ALL_TABS) {
    const el = $(`view-${v}`);
    if (el) el.hidden = v !== tab;
  }
  if (tab === "runs") loadRunsTable();
  if (tab === "sandboxes") loadSandboxes();
  if (tab === "models") loadModelsCatalog();
}
for (const b of document.querySelectorAll(".st-tab")) {
  b.onclick = () => showTab(b.dataset.tab);
}
$("btn-see-all-runs").onclick = () => showTab("runs");

// Status Pill
function setPill(state, text) {
  $("pill").dataset.state = state;
  $("pill-text").textContent = text;
}

// Shortcut Ctrl+L / Cmd+L
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "l") {
    e.preventDefault();
    if (currentTab === "sandboxes" && $("sb-input") && $("sb-composer").style.display !== "none") {
      $("sb-input").focus();
    } else {
      showTab("playground");
      const inp = $("play-input");
      if (inp) {
        inp.focus();
        inp.select();
      }
    }
  }
});

// Master Switch
async function toggleMasterSwitch() {
  try {
    const res = await fetch("api/engine/master_switch", {method: "POST"});
    if (res.ok) {
      const data = await res.json();
      updateMasterSwitchUI(data.state);
      toast("info", "Master Switch", `Engine stato: ${data.state}`);
    }
  } catch (err) {
    toast("error", "Master Switch", String(err));
  }
}
function updateMasterSwitchUI(state) {
  const btn = $("btn-master-switch");
  const txt = $("master-switch-text");
  const isStandby = (state === "STANDBY");
  btn.className = `st-btn--switch ${isStandby ? "standby" : "active"}`;
  txt.textContent = state;
}
$("btn-master-switch").onclick = toggleMasterSwitch;

// 8 Sparkline Cards Definitions
const METRICS = [
  {key: "speed", label: "Speed", icon: "gauge", unit: "t/s"},
  {key: "gpu", label: "GPU load", icon: "gpu", unit: "%"},
  {key: "vram", label: "VRAM", icon: "layers", unit: "GB"},
  {key: "kvreuse", label: "KV Cache Reuse", icon: "link", unit: "%", tone: "success"},
  {key: "temp", label: "GPU temp", icon: "thermometer", unit: "°C", tone: "warn"},
  {key: "power", label: "Power", icon: "bolt", unit: "W"},
  {key: "cpu", label: "CPU", icon: "cpu", unit: "%"},
  {key: "disk", label: "Disk read", icon: "disk", unit: "MB/s", tone: "info"},
];

$("metrics-grid").innerHTML = METRICS.map((m) => `
  <div class="st-card metric-card">
    <div class="st-metric">
      <span class="st-metric__label">${icon(m.icon, "st-icon st-icon--sm")}${esc(m.label)}</span>
      ${m.key === "speed" ? `
        <div class="speed-values">
          <div><span class="st-metric__value" id="mv-speed">–</span><span class="st-metric__sub" id="ms-speed">Decode</span></div>
          <div style="text-align:right;"><span class="st-metric__value" id="mv-prefill">–</span><span class="st-metric__sub" id="ms-prefill">Prefill</span></div>
        </div>
      ` : `
        <span class="st-metric__value" id="mv-${m.key}">–</span>
        <span class="st-metric__sub" id="ms-${m.key}"></span>
      `}
      <svg class="st-metric__spark" id="sp-${m.key}" viewBox="0 0 100 32" preserveAspectRatio="none"${m.tone ? ` data-tone="${m.tone}"` : ""}>
        <path class="area" fill="currentColor" opacity=".12"/>
        <path class="line" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
      </svg>
    </div>
  </div>
`).join("");

function spark(id, values, max) {
  const svg = $(id);
  if (!svg) return;
  const v = (values || []).map((x) => (x == null ? 0 : x));
  if (v.length < 2) {
    svg.querySelector(".line").setAttribute("d", "");
    svg.querySelector(".area").setAttribute("d", "");
    return;
  }
  const top = Math.max(max || 0, ...v, 1e-9);
  const pts = v.map((x, i) => [(i / (v.length - 1)) * 100, 30 - (x / top) * 26]);
  const line = pts.map((p, i) => `${i ? "L" : "M"}${p[0].toFixed(2)},${p[1].toFixed(2)}`).join("");
  svg.querySelector(".line").setAttribute("d", line);
  svg.querySelector(".area").setAttribute("d", `${line}L100,32L0,32Z`);
}

function setMetric(key, value, unit, sub) {
  const el = $(`mv-${key}`);
  if (el) el.innerHTML = value == null ? "–" : `${esc(value)}${unit ? `<small>${esc(unit)}</small>` : ""}`;
  const subEl = $(`ms-${key}`);
  if (subEl) subEl.textContent = sub || "";
}

// ------------------------------------------------------------------ Render HUD
let lastMetrics = null;

function renderHUD(m) {
  lastMetrics = m;
  const live = m.live || {};
  const hw = m.hardware || {};
  const st = m.hardware_static || {};
  const eng = m.engine || {};
  const h = m.history || {};
  const vramData = m.vram || {};

  // Status pill
  if (live.state === "reading") {
    setPill("reading", "Reading prompt / Prefill");
  } else if (live.state === "generating") {
    setPill("generating", `Generating · ${fmt(live.tok_s, 1)} tok/s`);
  } else {
    setPill("idle", "Idle");
  }

  // Model state card & Header badges
  for (const b of document.querySelectorAll("#state-badges .st-badge")) {
    b.classList.toggle("on", b.dataset.s === live.state);
  }
  const activeModelName = eng.model || "spark-x2.6-4b";
  $("live-active-model").textContent = activeModelName;
  $("hdr-model-badge").textContent = activeModelName;
  $("play-model-pill").textContent = `Model: ${activeModelName}`;

  if (eng.state) {
    updateMasterSwitchUI(eng.state);
  }

  // Header VRAM gauge
  const vramUsedBytes = vramData.dedicated_bytes_used || hw.gpu_mem_used || 0;
  const vramTotalBytes = vramData.dedicated_bytes_total || hw.gpu_mem_total || 17179869184;
  $("hdr-vram-val").textContent = `${gb(vramUsedBytes)} / ${gb(vramTotalBytes, 0)} GB`;
  $("hdr-vram-fill").style.width = `${Math.min(100, (100 * vramUsedBytes) / Math.max(1, vramTotalBytes))}%`;

  let stateLabel = "Waiting for inference requests";
  let stateDetail = "";
  let pct = 0;

  if (live.state === "reading") {
    stateLabel = "Reading prompt (Prefill)";
    stateDetail = `${fmt(live.prompt_tokens)} tokens`;
  } else if (live.state === "generating") {
    stateLabel = "Generating response tokens";
    stateDetail = `${fmt(live.generated)} tokens · ${fmt(live.tok_s, 1)} tok/s`;
    pct = live.max_tokens ? Math.min(100, (100 * live.generated) / live.max_tokens) : 40;
  }
  $("state-label").textContent = stateLabel;
  $("state-detail").textContent = stateDetail;
  $("state-bar").style.width = `${pct}%`;

  // Sparkline Metrics
  setMetric("speed", fmt(live.tok_s, 1), "t/s", live.state === "generating" ? "Generating now" : "Live decode");
  setMetric("prefill", fmt(live.prefill_tok_s_mean, 0), "t/s", "Prefill mean");
  spark("sp-speed", h.tok_s);

  setMetric("gpu", fmt(hw.gpu_util), "%", hw.gpu_name || st.gpu_name);
  spark("sp-gpu", h.gpu_util, 100);

  setMetric("vram", gb(vramUsedBytes), `/ ${gb(vramTotalBytes, 0)} GB`, `${fmt((vramUsedBytes / vramTotalBytes) * 100, 0)}% VRAM`);
  spark("sp-vram", h.gpu_mem_used, vramTotalBytes);

  setMetric("temp", fmt(hw.gpu_temp), "°C", hw.gpu_temp > 65 ? "Warm" : "Optimal");
  spark("sp-temp", h.gpu_temp, 90);

  setMetric("power", fmt(hw.gpu_power), "W", "of 180W limit");
  spark("sp-power", h.gpu_power, 180);

  // KV Cache Reuse Sparkline Card
  const recentRuns = m.recent_runs || [];
  const latestRun = recentRuns[0] || {};
  const kvPct = latestRun.kv_cache_reused_pct ?? (m.slots_summary && m.slots_summary.last_routing ? m.slots_summary.last_routing.kv_pct : 0);
  const kvRouting = latestRun.routing_strategy || (m.slots_summary && m.slots_summary.last_routing ? m.slots_summary.last_routing.routing_label : "LCP Ready");
  setMetric("kvreuse", fmt(kvPct, 1), "%", `${esc(kvRouting)}`);
  spark("sp-kvreuse", recentRuns.map(r => r.kv_cache_reused_pct || 0).reverse(), 100);

  setMetric("cpu", fmt(hw.cpu), "%", `${st.cores} cores · ${st.threads} threads`);
  spark("sp-cpu", h.cpu, 100);

  setMetric("disk", fmt(hw.disk_read_mb), "MB/s", `write ${fmt(hw.disk_write_mb, 1)} MB/s`);
  spark("sp-disk", h.disk_read_mb);

  // Context Gauge
  const ctxMax = eng.max_context || 32768;
  const lastPromptTok = (recentRuns[0] && recentRuns[0].prompt_tokens) || 0;
  const ctxFrac = Math.min(1, lastPromptTok / ctxMax);
  $("ctx-fill").setAttribute("stroke-dasharray", `${(235.6 * ctxFrac).toFixed(1)} 314.2`);
  $("ctx-pct").textContent = `${Math.round(ctxFrac * 100)}%`;
  $("ctx-sub").textContent = `${fmt(lastPromptTok)} / ${fmt(ctxMax)} tok`;

  // Memory Bars
  $("vram-text").textContent = `${gb(vramUsedBytes)} / ${gb(vramTotalBytes, 0)} GB`;
  $("vram-bar").style.width = `${Math.min(100, (100 * vramUsedBytes) / vramTotalBytes)}%`;

  $("ram-text").textContent = `${gb(hw.ram_used)} / ${gb(hw.ram_total, 0)} GB`;
  $("ram-bar").style.width = `${Math.min(100, (100 * hw.ram_used) / hw.ram_total)}%`;

  $("temp-text").textContent = `${fmt(hw.gpu_temp)} °C`;
  $("temp-bar").style.width = `${Math.min(100, hw.gpu_temp)}%`;

  // CecioClaw Agent Status Banner
  if (m.cecioclaw) renderCecioClawCard(m.cecioclaw);

  // Inference Slots Matrix
  if (m.slots) renderSlotsMatrix(m.slots, m.slots_summary);

  // Recent Runs in Live HUD
  renderLiveRuns(recentRuns);

  // System Tab Facts
  renderSystemFacts(hw, st, eng);
}

function renderSlotsMatrix(slots, summary) {
  if (!slots || !slots.length) return;
  const grid = $("slots-grid");
  const busyCount = summary ? summary.busy : slots.filter(s => s.state !== "idle").length;
  const totalCount = summary ? summary.total : slots.length;
  
  $("slots-summary-label").textContent = `${totalCount} Parallel Slots · LCP Continuous Batching`;
  const badge = $("slots-active-badge");
  badge.textContent = `${busyCount} / ${totalCount} Active`;
  badge.className = `st-badge ${busyCount > 0 ? "st-badge--generating" : ""}`;

  grid.innerHTML = slots.map(s => {
    const isBusy = s.state === "prefill" || s.state === "generating";
    const isGen = s.state === "generating";
    const badgeClass = isGen ? "slot-badge--generating" : (isBusy ? "slot-badge--prefill" : "slot-badge--idle");
    const stateLabel = isGen ? "Generating" : (s.state === "prefill" ? "Prefill" : "Idle");
    const agentLabel = s.agent && s.agent !== "Ready" ? s.agent : "Idle Worker";
    const routingLabel = s.routing && s.routing !== "idle" ? s.routing : "LCP Ready";
    const speedText = isGen ? `${fmt(s.tok_s, 1)} tok/s` : (isBusy ? "Evaluating prompt" : "Standby");

    return `
      <div class="slot-card ${isGen ? 'slot--generating' : (isBusy ? 'slot--busy' : '')}">
        <div class="slot-top">
          <span class="slot-name">Slot #${s.id}</span>
          <span class="slot-badge ${badgeClass}">${stateLabel}</span>
        </div>
        <div class="slot-agent">
          ${isBusy ? '⚡' : '💤'} <strong>${esc(agentLabel)}</strong>
          ${s.task_id != null ? `<span class="muted small">(task ${s.task_id})</span>` : ''}
        </div>
        <div class="slot-routing" title="${esc(routingLabel)}">
          🎯 ${esc(routingLabel)}
        </div>
        <div class="slot-speed">
          <span>Speed:</span>
          <strong>${speedText}</strong>
        </div>
        ${s.prompt_snippet ? `<div class="slot-footer-text muted" title="${esc(s.prompt_snippet)}">"${esc(s.prompt_snippet.slice(0, 42))}..."</div>` : ''}
      </div>
    `;
  }).join("");
}

function renderCecioClawCard(c) {
  const badge = $("cecio-status-badge");
  const isRunning = c.is_running;
  badge.textContent = isRunning ? "CecioClaw Running" : "CecioClaw Ready";
  badge.className = `st-badge ${isRunning ? "st-badge--generating" : ""}`;

  const act = c.active_run;
  $("cecio-agent-name").textContent = (act && act.agent) ? act.agent : (c.default_agent || "CecioClaw");
  $("cecio-agent-model").textContent = c.default_model ? `(${c.default_model})` : "";

  // Tools chips
  const tools = (act && act.tools_called && act.tools_called.length) 
    ? act.tools_called 
    : ((c.agents && c.agents[0] && c.agents[0].tools) || []);
  
  $("cecio-tools-chips").innerHTML = tools.slice(0, 6).map(t => 
    `<span class="chip" title="Tool">${esc(t)}</span>`
  ).join("");

  const detailsBox = $("cecio-live-details");
  if (act && act.is_recent && act.user_prompt) {
    detailsBox.hidden = false;
    $("cecio-turn-count").textContent = `Turn #${act.turns_count || 1} · ${act.modified_seconds_ago}s ago`;
    $("cecio-prompt-preview").textContent = act.user_prompt.slice(0, 250) + (act.user_prompt.length > 250 ? "..." : "");
  } else {
    detailsBox.hidden = true;
  }
}

function renderLiveRuns(runs) {
  const tbody = $("live-runs-body");
  if (!runs.length) {
    tbody.innerHTML = `<tr><td colspan="9" class="muted">No executions captured yet</td></tr>`;
    return;
  }
  tbody.innerHTML = runs.slice(0, 6).map((r) => `
    <tr>
      <td>${esc(r.datetime_str ? r.datetime_str.split(" ")[1] : "–")}</td>
      <td><strong>${esc(r.agent || "CecioClaw")}</strong></td>
      <td><span class="chip" style="font-size:10px;">Slot #${r.slot_id ?? 0}</span> <small class="muted">${esc((r.routing_strategy || 'LCP').split(' ')[0])}</small></td>
      <td class="num"><strong style="color:#10b981;">${fmt(r.kv_cache_reused_pct, 1)}%</strong></td>
      <td class="num">${fmt(r.prompt_tokens)}</td>
      <td class="num">${fmt(r.completion_tokens)}</td>
      <td class="num"><strong style="color:var(--st-accent);">${fmt(r.decode_tok_s, 1)}</strong></td>
      <td class="num">${fmt(r.ttft_ms)} ms</td>
      <td>
        <button class="st-btn st-btn--secondary" style="height:26px;padding:0 8px;font-size:11px;" onclick="inspectRun('${esc(r.id)}')">
          Inspect
        </button>
      </td>
    </tr>
  `).join("");
}

function renderSystemFacts(hw, st, eng) {
  $("hw-facts").innerHTML = `
    <dt>GPU Device</dt><dd>${esc(st.gpu_name || hw.gpu_name)}</dd>
    <dt>Dedicated VRAM</dt><dd>${gb(hw.gpu_mem_total, 0)} GB (${gb(hw.gpu_mem_used)} GB currently used)</dd>
    <dt>CPU</dt><dd>${esc(st.cpu_name)} (${st.cores} cores, ${st.threads} threads)</dd>
    <dt>System RAM</dt><dd>${gb(hw.ram_total, 0)} GB</dd>
  `;
  $("engine-facts").innerHTML = `
    <dt>Active Model</dt><dd><strong>${esc(eng.model)}</strong></dd>
    <dt>Max Context</dt><dd>${fmt(eng.max_context)} tokens</dd>
    <dt>Engine State</dt><dd><span class="st-badge">${esc(eng.state || "ACTIVE")}</span></dd>
    <dt>Backend URL</dt><dd><code>${esc(location.origin)}</code></dd>
  `;
}

// ------------------------------------------------------------------ Polling & SSE
async function pollMetrics() {
  try {
    const res = await fetch("metrics");
    if (res.ok) {
      const data = await res.json();
      renderHUD(data);
    }
  } catch (e) {}
  setTimeout(pollMetrics, 1000);
}
pollMetrics();

function initSSE() {
  try {
    const es = new EventSource("api/events");
    es.addEventListener("new_run", (e) => {
      const run = JSON.parse(e.data);
      toast("info", `Captured Run: ${run.agent || "Execution"}`, `${fmt(run.decode_tok_s, 1)} tok/s · ${run.completion_tokens} tokens`, 3500);
      if (currentTab === "runs") loadRunsTable();
    });
    es.addEventListener("live_speed", (e) => {
      const data = JSON.parse(e.data);
      if (lastMetrics) {
        lastMetrics.live.generated = data.generated;
        lastMetrics.live.tok_s = data.tok_s;
        renderHUD(lastMetrics);
      }
    });
    es.addEventListener("slots_update", (e) => {
      const data = JSON.parse(e.data);
      if (data.slots) {
        renderSlotsMatrix(data.slots, {
          total: data.slots.length,
          busy: data.slots.filter(s => s.state !== "idle").length,
          last_routing: data.last_routing
        });
      }
    });
    es.addEventListener("telemetry_update", (e) => {
      const telem = JSON.parse(e.data);
      if (lastMetrics && telem.vram) {
        lastMetrics.vram = telem.vram;
        lastMetrics.layers = telem.layers;
        lastMetrics.moe = telem.moe;
        lastMetrics.kv_cache = telem.kv_cache;
        renderHUD(lastMetrics);
      }
    });
  } catch (e) {
    console.error("SSE error:", e);
  }
}
initSSE();

// ------------------------------------------------------------------ Runs & History Table
let allRunsCache = [];

async function loadRunsTable() {
  try {
    const res = await fetch("api/runs");
    if (!res.ok) return;
    const data = await res.json();
    allRunsCache = data.runs || [];
    renderAllRunsTable(allRunsCache);
  } catch (e) {
    $("all-runs-body").innerHTML = `<tr><td colspan="11" class="muted">Error loading history</td></tr>`;
  }
}

function renderAllRunsTable(runs) {
  const tbody = $("all-runs-body");
  const filter = ($("runs-search").value || "").toLowerCase();
  const filtered = runs.filter((r) => 
    `${r.agent} ${r.model} ${r.source}`.toLowerCase().includes(filter)
  );

  if (!filtered.length) {
    tbody.innerHTML = `<tr><td colspan="13" class="muted">No matching runs found</td></tr>`;
    return;
  }

  tbody.innerHTML = filtered.map((r) => `
    <tr>
      <td>${esc(r.datetime_str)}</td>
      <td><span class="st-badge">${esc(r.source)}</span></td>
      <td><strong>${esc(r.agent)}</strong></td>
      <td><span class="chip" style="font-size:10px;">Slot #${r.slot_id ?? 0}</span></td>
      <td class="num"><strong style="color:#10b981;">${fmt(r.kv_cache_reused_pct, 1)}%</strong></td>
      <td><code class="small">${esc(r.model)}</code></td>
      <td class="num">${fmt(r.prompt_tokens)}</td>
      <td class="num">${fmt(r.completion_tokens)}</td>
      <td class="num"><strong style="color:var(--st-accent);">${fmt(r.decode_tok_s, 1)}</strong></td>
      <td class="num">${fmt(r.ttft_ms)} ms</td>
      <td class="num">${fmt(r.duration_s, 1)} s</td>
      <td>${(r.tools_called || []).map((t) => `<span class="chip">${esc(t)}</span>`).join(" ")}</td>
      <td>
        <button class="st-btn st-btn--secondary" style="height:28px;padding:0 10px;font-size:12px;" onclick="inspectRun('${esc(r.id)}')">
          Inspect
        </button>
      </td>
    </tr>
  `).join("");
}

$("runs-search").oninput = () => renderAllRunsTable(allRunsCache);

$("btn-clear-history").onclick = async () => {
  if (confirm("Are you sure you want to clear all history?")) {
    await fetch("api/clear", {method: "POST"});
    toast("success", "History cleared");
    loadRunsTable();
  }
};

// ------------------------------------------------------------------ Run Detail Modal
window.inspectRun = async function(runId) {
  try {
    const res = await fetch(`api/runs/${runId}`);
    if (!res.ok) throw new Error("Run not found");
    const r = await res.json();

    $("modal-title").textContent = `Run: ${r.agent} (${r.datetime_str})`;
    $("modal-subtitle").textContent = `Model: ${r.model} · ID: ${r.id}`;

    $("modal-stats").innerHTML = `
      <div class="stat-box"><span>Decode Speed</span><strong>${fmt(r.decode_tok_s, 1)} tok/s</strong></div>
      <div class="stat-box"><span>Prefill Speed</span><strong>${fmt(r.prefill_tok_s, 0)} tok/s</strong></div>
      <div class="stat-box"><span>TTFT</span><strong>${fmt(r.ttft_ms)} ms</strong></div>
      <div class="stat-box"><span>Duration</span><strong>${fmt(r.duration_s, 1)} s</strong></div>
      <div class="stat-box"><span>Prompt Tokens</span><strong>${fmt(r.prompt_tokens)}</strong></div>
      <div class="stat-box"><span>Output Tokens</span><strong>${fmt(r.completion_tokens)}</strong></div>
      <div class="stat-box"><span>Inference Slot</span><strong>Slot #${r.slot_id ?? 0}</strong></div>
      <div class="stat-box"><span>Routing Strategy</span><strong style="font-size:13px;">${esc(r.routing_strategy || 'LCP')}</strong></div>
      <div class="stat-box"><span>KV Cache Reused</span><strong style="color:#10b981;">${fmt(r.kv_cache_reused_pct, 1)}%</strong></div>
      <div class="stat-box"><span>Cached Tokens</span><strong>${fmt(r.cached_tokens || 0)} tok</strong></div>
      <div class="stat-box"><span>Total Tokens</span><strong>${fmt(r.total_tokens)}</strong></div>
      <div class="stat-box"><span>Source</span><strong>${esc(r.source)}</strong></div>
    `;

    // System Prompt
    if (r.system_prompt) {
      $("modal-system-prompt-section").hidden = false;
      $("modal-system-prompt").textContent = r.system_prompt;
      $("modal-copy-sys").onclick = () => {
        navigator.clipboard.writeText(r.system_prompt);
        toast("success", "System Prompt Copiato");
      };
    } else {
      $("modal-system-prompt-section").hidden = true;
    }

    // Tools
    if (r.tools_called && r.tools_called.length) {
      $("modal-tools-section").hidden = false;
      $("modal-tools").innerHTML = r.tools_called.map((t) => `<span class="chip">${esc(t)}</span>`).join("");
    } else {
      $("modal-tools-section").hidden = true;
    }

    // Prompt
    $("modal-prompt").textContent = r.user_prompt || "(No prompt captured)";

    // Thinking
    if (r.thinking) {
      $("modal-thinking-section").hidden = false;
      $("modal-thinking").textContent = r.thinking;
    } else {
      $("modal-thinking-section").hidden = true;
    }

    // Response
    $("modal-response").textContent = r.response_text || "(Output not captured)";

    // Exact Request Payload JSON
    if (r.exact_request_json) {
      $("modal-exact-request-section").hidden = false;
      let prettyJson = r.exact_request_json;
      try {
        prettyJson = JSON.stringify(JSON.parse(r.exact_request_json), null, 2);
      } catch (e) {}
      $("modal-exact-request").textContent = prettyJson;
      $("modal-copy-req").onclick = () => {
        navigator.clipboard.writeText(prettyJson);
        toast("success", "Payload JSON Copiato");
      };
    } else {
      $("modal-exact-request-section").hidden = true;
    }

    // Raw Log
    $("modal-raw").textContent = r.raw_log || "";

    $("detail-modal").hidden = false;
  } catch (e) {
    toast("error", "Error loading details", String(e));
  }
};

$("modal-close").onclick = () => $("detail-modal").hidden = true;
$("detail-modal").onclick = (e) => {
  if (e.target === $("detail-modal")) $("detail-modal").hidden = true;
};

// ------------------------------------------------------------------ Eject / Free VRAM
async function ejectVRAM() {
  try {
    toast("info", "Ejecting model...", "Freeing GPU VRAM", 2000);
    const res = await fetch("api/engine/eject", {method: "POST"});
    const data = await res.json();
    toast("success", "VRAM Cleared", data.message || "Model ejected", 3500);
  } catch (e) {
    try {
      const res2 = await fetch("unload", {method: "POST"});
      const data2 = await res2.json();
      toast("success", "VRAM Cleared", data2.message || "Model unloaded", 3500);
    } catch (err) {
      toast("error", "Eject failed", String(err));
    }
  }
}
$("btn-unload-vram").onclick = ejectVRAM;
$("btn-force-unload").onclick = ejectVRAM;

// ------------------------------------------------------------------ Unified Message Bubble Renderer
function renderMessageHtml(role, text, thinking, banners, meta = {}) {
  let html = "";
  // System banners
  if (banners && banners.length) {
    for (const b of banners) {
      if (b) html += `<div class="system-banner">⚠️ ${esc(b.replace(/^>\s*/, ""))}</div>`;
    }
  }

  // Thinking accordion
  if (thinking) {
    const dur = meta.thinking_duration_s || 0.0;
    const toks = meta.thinking_tokens || Math.round(thinking.length / 4);
    html += `
      <details class="think-accordion" open>
        <summary class="think-summary">▼ Pensato per ${dur.toFixed(1)} secondi (${toks} token)</summary>
        <div class="think-body">${esc(thinking)}</div>
      </details>
    `;
  }

  // Clean markdown / text
  html += `<div>${esc(text).replace(/\n/g, "<br>")}</div>`;
  return html;
}

// ------------------------------------------------------------------ Unified Production Chat
let playMessages = [];
let playBusy = false;

$("play-composer").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("play-input").value.trim();
  if (!text || playBusy) return;

  $("play-empty").hidden = true;
  $("play-input").value = "";

  // Append User message
  const userDiv = document.createElement("div");
  userDiv.className = "st-msg st-msg--user";
  userDiv.innerHTML = `<div class="st-bubble">${esc(text)}</div>`;
  $("play-chat").appendChild(userDiv);
  playMessages.push({role: "user", content: text});

  // Assistant bubble placeholder
  const astDiv = document.createElement("div");
  astDiv.className = "st-msg st-msg--assistant";
  astDiv.innerHTML = `<div class="st-bubble">Elaborazione risposta...</div>`;
  $("play-chat").appendChild(astDiv);
  const bubble = astDiv.querySelector(".st-bubble");

  playBusy = true;
  $("play-send-btn").disabled = true;

  try {
    const res = await fetch("api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({messages: playMessages})
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({detail: "Server Error"}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }

    const data = await res.json();
    bubble.innerHTML = renderMessageHtml(
      "assistant",
      data.content,
      data.thinking,
      data.system_banners,
      {thinking_duration_s: data.thinking_duration_s, thinking_tokens: data.thinking_tokens}
    );
    playMessages.push({role: "assistant", content: data.content});
  } catch (err) {
    bubble.innerHTML = `<div class="muted">Errore: ${esc(err.message)}</div>`;
  } finally {
    playBusy = false;
    $("play-send-btn").disabled = false;
    $("play-scroll").scrollTop = $("play-scroll").scrollHeight;
  }
};

// ------------------------------------------------------------------ Air-Gapped Sandboxes
let activeSandboxId = null;
let sbChatMessages = [];

async function loadSandboxes() {
  const listEl = $("sandboxes-list");
  try {
    const res = await fetch("api/sandboxes");
    if (!res.ok) return;
    const data = await res.json();
    const sbs = data.sandboxes || [];

    if (!sbs.length) {
      listEl.innerHTML = `<div class="muted small">Nessuna sandbox attiva. Crea la prima con il pulsante sopra.</div>`;
      return;
    }

    listEl.innerHTML = sbs.map((s) => `
      <div class="sandbox-item ${s.sandbox_id === activeSandboxId ? 'selected' : ''}" onclick="selectSandbox('${esc(s.sandbox_id)}')">
        <div>
          <strong style="font-size:13px;">${esc(s.sandbox_id)}</strong>
          <div class="muted small">Clonato da: ${esc(s.cloned_from)}</div>
        </div>
        <span class="st-badge">${esc(s.status)}</span>
      </div>
    `).join("");
  } catch (e) {
    listEl.innerHTML = `<div class="muted small">Errore caricamento sandbox.</div>`;
  }
}

window.selectSandbox = async function(id) {
  activeSandboxId = id;
  loadSandboxes();

  $("sb-active-badge").textContent = `Sandbox: ${id}`;
  $("sb-agent-title").textContent = `(Air-Gapped Isolation)`;
  $("btn-delete-selected-sb").style.display = "inline-flex";
  $("sb-composer").style.display = "block";
  $("sb-chat-placeholder").style.display = "none";
  sbChatMessages = [];
  $("sb-chat-box").innerHTML = "";

  try {
    const res = await fetch(`api/sandboxes/${id}`);
    if (res.ok) {
      const data = await res.json();
      const meta = data.sandbox || {};
      const welcomeDiv = document.createElement("div");
      welcomeDiv.className = "st-msg st-msg--assistant";
      welcomeDiv.innerHTML = `<div class="st-bubble"><small class="muted">[Air-Gap Initialized]</small><br>Sei connesso alla sandbox <code>${esc(id)}</code> (Agente: <strong>${esc(meta.cloned_from)}</strong>). Filesystem isolato su <code>sandboxes/${esc(id)}/workspace</code>.</div>`;
      $("sb-chat-box").appendChild(welcomeDiv);
    }
  } catch (e) {}
};

$("btn-delete-selected-sb").onclick = async () => {
  if (!activeSandboxId) return;
  if (confirm(`Sei sicuro di voler eliminare definitivamente la sandbox ${activeSandboxId}?`)) {
    try {
      const res = await fetch(`api/sandboxes/${activeSandboxId}`, {method: "DELETE"});
      if (res.ok) {
        toast("success", "Sandbox Eliminata", activeSandboxId);
        activeSandboxId = null;
        $("sb-active-badge").textContent = "Nessuna Sandbox Selezionata";
        $("sb-agent-title").textContent = "";
        $("btn-delete-selected-sb").style.display = "none";
        $("sb-composer").style.display = "none";
        $("sb-chat-box").innerHTML = `<div class="muted small text-center" id="sb-chat-placeholder">Seleziona una sandbox per avviare una sessione isolata.</div>`;
        loadSandboxes();
      }
    } catch (e) {
      toast("error", "Eliminazione fallita", String(e));
    }
  }
};

$("sb-composer").onsubmit = async (e) => {
  e.preventDefault();
  const text = $("sb-input").value.trim();
  if (!text || !activeSandboxId) return;

  $("sb-input").value = "";

  const userDiv = document.createElement("div");
  userDiv.className = "st-msg st-msg--user";
  userDiv.innerHTML = `<div class="st-bubble">${esc(text)}</div>`;
  $("sb-chat-box").appendChild(userDiv);
  sbChatMessages.push({role: "user", content: text});

  const astDiv = document.createElement("div");
  astDiv.className = "st-msg st-msg--assistant";
  astDiv.innerHTML = `<div class="st-bubble">Elaborazione in sandbox isolata...</div>`;
  $("sb-chat-box").appendChild(astDiv);
  const bubble = astDiv.querySelector(".st-bubble");

  $("sb-send-btn").disabled = true;

  try {
    const res = await fetch("api/sandbox/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({sandbox_id: activeSandboxId, messages: sbChatMessages})
    });

    if (!res.ok) {
      const err = await res.json().catch(() => ({detail: "Sandbox Chat Error"}));
      throw new Error(err.detail || `HTTP ${res.status}`);
    }

    const data = await res.json();
    bubble.innerHTML = renderMessageHtml(
      "assistant",
      data.content,
      data.thinking,
      data.system_banners,
      {thinking_duration_s: data.thinking_duration_s, thinking_tokens: data.thinking_tokens}
    );
    sbChatMessages.push({role: "assistant", content: data.content});
  } catch (err) {
    bubble.innerHTML = `<div class="muted">Errore Sandbox: ${esc(err.message)}</div>`;
  } finally {
    $("sb-send-btn").disabled = false;
    $("sb-chat-scroll").scrollTop = $("sb-chat-scroll").scrollHeight;
  }
};

// Create Sandbox Modal
$("btn-open-create-sandbox").onclick = () => {
  $("sb-form-id").value = `sb_${Math.random().toString(36).substring(2, 9)}`;
  $("create-sb-modal").hidden = false;
};
$("create-sb-close").onclick = () => $("create-sb-modal").hidden = true;
$("create-sb-cancel").onclick = () => $("create-sb-modal").hidden = true;

$("create-sb-form").onsubmit = async (e) => {
  e.preventDefault();
  const id = $("sb-form-id").value.trim();
  const agent = $("sb-form-agent").value;
  const tmpl = $("sb-form-template").value || null;

  try {
    const res = await fetch("api/sandboxes/create", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({sandbox_id: id, source_agent: agent, seed_template: tmpl})
    });

    if (!res.ok) {
      const err = await res.json();
      throw new Error(err.detail || "Errore creazione sandbox");
    }

    toast("success", "Sandbox Creata", id);
    $("create-sb-modal").hidden = true;
    loadSandboxes();
    selectSandbox(id);
  } catch (err) {
    toast("error", "Creazione Sandbox fallita", String(err));
  }
};

// ------------------------------------------------------------------ Model Library & HuggingFace
let catalogModels = [];
let selectedModelKey = null;

async function loadModelsCatalog() {
  const listEl = $("models-catalog-list");
  try {
    const res = await fetch("api/models");
    if (!res.ok) return;
    const data = await res.json();
    catalogModels = data.models || [];

    if (!catalogModels.length) {
      listEl.innerHTML = `<div class="muted small">Nessun file .gguf trovato in models/. Scarica un modello con il box sopra.</div>`;
      return;
    }

    listEl.innerHTML = catalogModels.map((m) => `
      <div class="catalog-item ${m.stem === selectedModelKey ? 'selected' : ''}" onclick="selectModel('${esc(m.stem)}')">
        <div class="catalog-item-title">
          <span>${esc(m.name)}</span>
          <span class="muted small">${esc(m.quantization || 'Q4_K_M')}</span>
        </div>
        <div class="catalog-item-sub">
          <span>${m.size_gb ? m.size_gb + ' GB' : ''}</span>
          <span>·</span>
          <span>${esc(m.architecture || 'spark')}</span>
          <span>·</span>
          <span>${m.is_moe ? 'MoE (' + (m.expert_count || 8) + ' esp)' : 'Dense (' + (m.layers || 33) + ' layers)'}</span>
        </div>
      </div>
    `).join("");

    if (!selectedModelKey && catalogModels.length > 0) {
      selectModel(catalogModels[0].stem);
    }
  } catch (e) {
    listEl.innerHTML = `<div class="muted small">Errore scansione models/.</div>`;
  }
}

window.selectModel = function(stem) {
  selectedModelKey = stem;
  const m = catalogModels.find(x => x.stem === stem);
  if (!m) return;

  // Drawer Tab 1: Info
  $("dtab-info-stats").innerHTML = `
    <div class="stat-box"><span>Architettura</span><strong>${esc(m.architecture || 'spark')}</strong></div>
    <div class="stat-box"><span>Tipo Rete</span><strong>${m.is_moe ? 'MoE' : 'Dense'}</strong></div>
    <div class="stat-box"><span>Layers / Blocchi</span><strong>${m.layers || m.block_count || 33}</strong></div>
    <div class="stat-box"><span>Quantizzazione</span><strong>${esc(m.quantization || 'Q4_K_M')}</strong></div>
    <div class="stat-box"><span>Dimensioni Disco</span><strong>${m.size_gb || 0} GB</strong></div>
    <div class="stat-box"><span>Max Context</span><strong>${fmt(m.context_length || 32768)}</strong></div>
  `;

  $("dtab-info-facts").innerHTML = `
    <dt>Filename</dt><dd><code>${esc(m.name)}</code></dd>
    <dt>Percorso File</dt><dd><small><code>${esc(m.path)}</code></small></dd>
    <dt>Stato VRAM</dt><dd><span class="st-badge">${selectedModelKey === $("hdr-model-badge").textContent ? 'ATTIVO IN VRAM' : 'Disponibile su SSD'}</span></dd>
  `;

  // Drawer Tab 2: Load params
  $("load-gpu-layers-range").value = 99;
  $("load-gpu-layers-val").textContent = "99";
  $("load-ctx-size").value = m.context_length || 32768;

  for (const el of document.querySelectorAll(".catalog-item")) {
    el.classList.toggle("selected", el.innerText.includes(m.name));
  }
};

// Drawer Tabs switcher
for (const tabBtn of document.querySelectorAll(".drawer-tab")) {
  tabBtn.onclick = () => {
    for (const b of document.querySelectorAll(".drawer-tab")) b.classList.remove("active");
    tabBtn.classList.add("active");
    const dtab = tabBtn.dataset.dtab;
    $("dtab-content-info").style.display = dtab === "info" ? "flex" : "none";
    $("dtab-content-load").style.display = dtab === "load" ? "flex" : "none";
    $("dtab-content-infer").style.display = dtab === "infer" ? "flex" : "none";
  };
}

$("load-gpu-layers-range").oninput = (e) => {
  $("load-gpu-layers-val").textContent = e.target.value;
};

// Hot-Swap Model
$("btn-load-hotswap-model").onclick = async () => {
  if (!selectedModelKey) return;
  try {
    toast("info", "Caricamento Modello...", selectedModelKey, 2500);
    const lp = {
      n_gpu_layers: parseInt($("load-gpu-layers-range").value, 10),
      ctx_size: parseInt($("load-ctx-size").value, 10),
      threads: parseInt($("load-threads").value, 10),
      flash_attn: $("load-flash-attn").checked
    };
    const res = await fetch("api/engine/hotswap", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({target_model: selectedModelKey, load_params: lp})
    });
    if (res.ok) {
      const data = await res.json();
      toast("success", "Modello Caricato con Successo!", `${selectedModelKey} (${data.duration_seconds}s)`);
      $("hdr-model-badge").textContent = selectedModelKey;
      $("live-active-model").textContent = selectedModelKey;
    } else {
      const err = await res.json();
      throw new Error(err.detail || "Errore Hot-Swap");
    }
  } catch (err) {
    toast("error", "Hot-Swap fallito", String(err));
  }
};

// Quick Inference in Drawer
$("btn-drawer-infer-run").onclick = async () => {
  const prompt = $("drawer-infer-prompt").value.trim();
  if (!prompt) return;
  const outBox = $("drawer-infer-output");
  outBox.textContent = "Inferenza in corso...";

  try {
    const res = await fetch("api/chat", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        messages: [{role: "user", content: prompt}],
        model: selectedModelKey || undefined
      })
    });
    const data = await res.json();
    let text = data.content || "";
    if (data.thinking) {
      text = `[Thinking / Reasoning]:\n${data.thinking}\n\n[Risposta]:\n${text}`;
    }
    outBox.textContent = text;
  } catch (e) {
    outBox.textContent = `Errore inferenza: ${e.message}`;
  }
};

// HuggingFace Downloader
$("btn-hf-download").onclick = async () => {
  const repo = $("hf-repo-input").value.trim();
  const file = $("hf-file-input").value.trim();
  if (!repo && !file) {
    toast("warn", "Attenzione", "Inserisci Repo ID o Filename");
    return;
  }
  try {
    toast("info", "Download Avviato", `${repo} / ${file}`);
    const res = await fetch("api/models/download", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({repo_id: repo, filename: file})
    });
    if (res.ok) {
      const data = await res.json();
      toast("success", "Download Completato!", data.filename);
      loadModelsCatalog();
    } else {
      const err = await res.json();
      throw new Error(err.detail || "Download fallito");
    }
  } catch (err) {
    toast("error", "Download HF fallito", String(err));
  }
};
