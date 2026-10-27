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
function showTab(tab) {
  currentTab = tab;
  for (const b of document.querySelectorAll(".st-tab")) {
    b.setAttribute("aria-selected", String(b.dataset.tab === tab));
  }
  for (const v of ["monitor", "runs", "playground", "system"]) {
    $(`view-${v}`).hidden = v !== tab;
  }
  if (tab === "runs") loadRunsTable();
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

  // Status pill
  if (live.state === "reading") {
    setPill("reading", "Reading prompt / Prefill");
  } else if (live.state === "generating") {
    setPill("generating", `Generating · ${fmt(live.tok_s, 1)} tok/s`);
  } else {
    setPill("idle", "Idle");
  }

  // Model state card
  for (const b of document.querySelectorAll("#state-badges .st-badge")) {
    b.classList.toggle("on", b.dataset.s === live.state);
  }
  $("live-active-model").textContent = eng.model || "Local Engine";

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

  setMetric("vram", gb(hw.gpu_mem_used), `/ ${gb(hw.gpu_mem_total, 0)} GB`, `${fmt((hw.gpu_mem_used / hw.gpu_mem_total) * 100, 0)}% VRAM`);
  spark("sp-vram", h.gpu_mem_used, hw.gpu_mem_total);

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
  $("vram-text").textContent = `${gb(hw.gpu_mem_used)} / ${gb(hw.gpu_mem_total, 0)} GB`;
  $("vram-bar").style.width = `${Math.min(100, (100 * hw.gpu_mem_used) / hw.gpu_mem_total)}%`;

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

// SSE Event Stream for instant updates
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

// ------------------------------------------------------------------ Free VRAM
async function unloadVRAM() {
  try {
    toast("info", "Unloading models...", "Freeing GPU VRAM", 2000);
    const res = await fetch("unload", {method: "POST"});
    const data = await res.json();
    toast("success", "VRAM Cleared", data.message || "Model unloaded", 3500);
  } catch (e) {
    toast("error", "Unload failed", String(e));
  }
}
$("btn-unload-vram").onclick = unloadVRAM;
$("btn-force-unload").onclick = unloadVRAM;

// ------------------------------------------------------------------ Playground Chat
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

  // Assistant bubble
  const astDiv = document.createElement("div");
  astDiv.className = "st-msg st-msg--assistant";
  astDiv.innerHTML = `<div class="st-bubble">Writing...</div>`;
  $("play-chat").appendChild(astDiv);
  const bubble = astDiv.querySelector(".st-bubble");

  playBusy = true;
  $("play-send-btn").disabled = true;

  try {
    const res = await fetch("v1/chat/completions", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({messages: playMessages, stream: true})
    });

    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let ans = "";
    bubble.textContent = "";

    while (true) {
      const {done, value} = await reader.read();
      if (done) break;
      const chunk = dec.decode(value, {stream: true});
      for (const line of chunk.split("\n")) {
        if (line.startsWith("data:") && !line.includes("[DONE]")) {
          try {
            const j = JSON.parse(line.slice(5).trim());
            const d = (j.choices && j.choices[0] && j.choices[0].delta) || {};
            if (d.content) {
              ans += d.content;
              bubble.textContent = ans;
            }
          } catch (_) {}
        }
      }
    }
    playMessages.push({role: "assistant", content: ans});
  } catch (err) {
    bubble.textContent = `Error: ${err.message}`;
  } finally {
    playBusy = false;
    $("play-send-btn").disabled = false;
  }
};
