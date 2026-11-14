/**
 * CecioClaw Web Station SPA — Pure Vanilla ES2022 Reactive Client
 * Port 8055 | Zero npm build | Dark Theme LM Studio Style
 */

// ------------------------------------------------ State Management
const state = {
  activeTab: 'hub',
  activeSandbox: 'sb_default',
  activeSession: null,
  activeDrawerTab: 'prompt',
  activeInspectorTab: 'info',
  selectedCatalogModel: null,
  models: [],
  sandboxes: [],
  sessions: [],
  tools: [],
  activeToolsSet: new Set(),
  currentWorkspacePath: '',
  telemetry: null,
  kernelStatus: null,
  channels: null,
  activeModel: 'spark-x2.6-4b',
  engineState: 'STANDBY',
  sseConnected: false,
};

// ------------------------------------------------ Utilities
function escapeHtml(str) {
  if (str === null || str === undefined) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function formatBytes(bytes, decimals = 1) {
  if (!bytes || bytes <= 0) return '0 B';
  const k = 1024;
  const dm = decimals < 0 ? 0 : decimals;
  const sizes = ['B', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
}

function showToast(message, type = 'info') {
  const container = document.getElementById('toast-container');
  if (!container) return;
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.textContent = message;
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateX(100%)';
    toast.style.transition = 'all 0.3s ease';
    setTimeout(() => toast.remove(), 300);
  }, 4000);
}

// ------------------------------------------------ API Client
const api = {
  async get(url) {
    const res = await fetch(url);
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${await res.text()}`);
    return await res.json();
  },
  async post(url, data = {}) {
    const res = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    });
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${await res.text()}`);
    return await res.json();
  },
  async delete(url) {
    const res = await fetch(url, { method: 'DELETE' });
    if (!res.ok) throw new Error(`HTTP ${res.status}: ${await res.text()}`);
    return await res.json();
  },
};

// ------------------------------------------------ Initialization
document.addEventListener('DOMContentLoaded', () => {
  initNavigation();
  initHeaderControls();
  initHubTab();
  initSandboxTab();
  initModelsTab();
  initQuickSwitcherModal();
  initSSE();
  startTelemetryPolling();

  // Load initial datasets
  refreshAllData();
});

async function refreshAllData() {
  await Promise.allSettled([
    loadKernelAndChannels(),
    loadModelsCatalog(),
    loadSandboxes(),
    loadToolsList(),
  ]);
}

// ------------------------------------------------ Navigation
function initNavigation() {
  const tabs = document.querySelectorAll('.nav-tab');
  tabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const target = tab.dataset.tab;
      switchTab(target);
    });
  });
}

function switchTab(tabId) {
  state.activeTab = tabId;
  document.querySelectorAll('.nav-tab').forEach((t) => {
    t.classList.toggle('active', t.dataset.tab === tabId);
    t.setAttribute('aria-selected', t.dataset.tab === tabId);
  });
  document.querySelectorAll('.tab-panel').forEach((p) => {
    p.classList.toggle('active', p.id === `tab-${tabId}`);
  });

  if (tabId === 'hub') loadKernelAndChannels();
  if (tabId === 'sandbox') loadSandboxData();
  if (tabId === 'models') loadModelsCatalog();
}

// ------------------------------------------------ Header Controls
function initHeaderControls() {
  // Master Switch
  const masterSwitch = document.getElementById('btn-master-switch');
  if (masterSwitch) {
    masterSwitch.addEventListener('click', async () => {
      try {
        const res = await api.post('/api/engine/master_switch', {});
        updateMasterSwitchUI(res.state);
        showToast(`Master Switch: ${res.state}`, 'info');
      } catch (err) {
        showToast(`Errore Master Switch: ${err.message}`, 'error');
      }
    });
  }

  // Eject VRAM
  const ejectBtn = document.getElementById('btn-eject-vram');
  if (ejectBtn) {
    ejectBtn.addEventListener('click', async () => {
      if (!confirm('Confermi espulsione modello e liberazione immediata della VRAM?')) return;
      try {
        const res = await api.post('/api/engine/eject', {});
        showToast(res.message || 'VRAM liberata con successo', 'success');
        updateMasterSwitchUI('STANDBY');
        loadKernelAndChannels();
      } catch (err) {
        showToast(`Errore Eject: ${err.message}`, 'error');
      }
    });
  }

  // Quick Model Switcher Trigger
  const quickModelBtn = document.getElementById('btn-quick-model');
  if (quickModelBtn) {
    quickModelBtn.addEventListener('click', openQuickModelModal);
  }
}

function updateMasterSwitchUI(stateVal) {
  state.engineState = stateVal || 'STANDBY';
  const masterSwitch = document.getElementById('btn-master-switch');
  const label = document.getElementById('master-switch-label');
  if (!masterSwitch || !label) return;

  const isActive = state.engineState.toUpperCase() === 'ACTIVE';
  masterSwitch.className = `master-switch ${isActive ? 'active' : 'standby'}`;
  label.textContent = isActive ? 'ACTIVE' : 'STANDBY';
}

function updateVRAMGaugeUI(vram) {
  if (!vram) return;
  const usedGB = (vram.dedicated_bytes_used / (1024 ** 3)).toFixed(1);
  const totalGB = (vram.dedicated_bytes_total / (1024 ** 3)).toFixed(1);
  const pct = vram.dedicated_bytes_total > 0
    ? Math.min(100, Math.round((vram.dedicated_bytes_used / vram.dedicated_bytes_total) * 100))
    : 0;

  const textEl = document.getElementById('hdr-vram-text');
  const fillEl = document.getElementById('hdr-vram-fill');

  if (textEl) textEl.textContent = `${usedGB} / ${totalGB} GB`;
  if (fillEl) {
    fillEl.style.width = `${pct}%`;
    if (pct > 90) {
      fillEl.style.background = 'var(--accent-crimson)';
    } else if (pct > 75) {
      fillEl.style.background = 'var(--accent-amber)';
    } else {
      fillEl.style.background = 'var(--accent-emerald)';
    }
  }
}

// ------------------------------------------------ Real-time SSE & Polling
function initSSE() {
  try {
    const evtSource = new EventSource('/api/events');
    evtSource.addEventListener('connected', () => {
      state.sseConnected = true;
    });

    evtSource.addEventListener('telemetry_update', (e) => {
      try {
        const data = JSON.parse(e.data);
        state.telemetry = data;
        if (data.vram) updateVRAMGaugeUI(data.vram);
        if (state.activeTab === 'hub') renderHubTelemetry(data);
      } catch (err) {}
    });

    evtSource.onerror = () => {
      state.sseConnected = false;
    };
  } catch (err) {
    state.sseConnected = false;
  }
}

function startTelemetryPolling() {
  setInterval(async () => {
    try {
      const metrics = await api.get('/metrics');
      if (metrics.vram) updateVRAMGaugeUI(metrics.vram);
      if (metrics.engine) {
        state.activeModel = metrics.engine.model || state.activeModel;
        const activeModelEl = document.getElementById('hdr-active-model');
        if (activeModelEl) activeModelEl.textContent = state.activeModel;
        updateMasterSwitchUI(metrics.engine.state);
      }
      if (state.activeTab === 'hub') {
        renderHubTelemetry(metrics);
      }
    } catch (err) {}
  }, 3500);
}

// ------------------------------------------------ Tab 1: Hub Produzione
function initHubTab() {
  // Event listeners for Hub refresh button if present
  const refreshHubBtn = document.getElementById('btn-refresh-hub');
  if (refreshHubBtn) {
    refreshHubBtn.addEventListener('click', loadKernelAndChannels);
  }
}

async function loadKernelAndChannels() {
  try {
    const [kernel, channels, engine] = await Promise.all([
      api.get('/api/kernel/status'),
      api.get('/api/channels'),
      api.get('/api/engine/status'),
    ]);

    state.kernelStatus = kernel;
    state.channels = channels;
    state.activeModel = kernel.active_model || engine.active_model || state.activeModel;
    state.engineState = kernel.engine_state || engine.state || state.engineState;

    // Update Header active model
    const activeModelEl = document.getElementById('hdr-active-model');
    if (activeModelEl) activeModelEl.textContent = state.activeModel;
    updateMasterSwitchUI(state.engineState);

    // Render Kernel Cards
    const pidEl = document.getElementById('hub-pid');
    const uptimeEl = document.getElementById('hub-uptime');
    const memEl = document.getElementById('hub-memory');
    const agentEl = document.getElementById('hub-default-agent');
    const engineEl = document.getElementById('hub-engine-state');

    if (pidEl) pidEl.textContent = kernel.pid || '--';
    if (uptimeEl) {
      const up = kernel.uptime_seconds || 0;
      const m = Math.floor(up / 60);
      const s = Math.floor(up % 60);
      uptimeEl.textContent = `${m}m ${s}s`;
    }
    if (memEl && kernel.memory) {
      memEl.textContent = `${kernel.memory.rss_mb || 0} MB`;
    }
    if (agentEl) agentEl.textContent = kernel.default_agent || 'BradiBot';
    if (engineEl) {
      engineEl.textContent = state.engineState;
      engineEl.className = `badge-status ${state.engineState.toLowerCase() === 'active' ? 'active' : 'standby'}`;
    }

    // Render Channels
    const chList = channels.channels || [];
    chList.forEach((ch) => {
      const badge = document.getElementById(`hub-ch-${ch.name}-badge`);
      const detail = document.getElementById(`hub-ch-${ch.name}-detail`);
      if (badge) {
        badge.textContent = ch.status.toUpperCase();
        badge.className = `badge-status ${ch.status.toLowerCase()}`;
      }
      if (detail) {
        if (ch.name === 'web') detail.textContent = `Port ${ch.port} · ${ch.active_sse || 0} SSE`;
        if (ch.name === 'telegram') detail.textContent = ch.configured ? 'Token configurato · Long Polling' : 'Non configurato';
        if (ch.name === 'cli') detail.textContent = 'TTY Terminal Listener attivo';
      }
    });
  } catch (err) {}
}

function renderHubTelemetry(data) {
  if (!data) return;
  const hw = data.hardware || {};
  const gpuNameEl = document.getElementById('hub-gpu-name');
  const gpuUtilEl = document.getElementById('hub-gpu-util');
  const gpuTempEl = document.getElementById('hub-gpu-temp');
  const gpuPowerEl = document.getElementById('hub-gpu-power');
  const cpuUtilEl = document.getElementById('hub-cpu-util');
  const ramEl = document.getElementById('hub-ram-used');

  if (gpuNameEl) gpuNameEl.textContent = hw.gpu_name || 'Direct3D / Vulkan GPU';
  if (gpuUtilEl) gpuUtilEl.textContent = `${Math.round(hw.gpu_util || 0)}%`;
  if (gpuTempEl) gpuTempEl.textContent = `${Math.round(hw.gpu_temp || 0)} °C`;
  if (gpuPowerEl) gpuPowerEl.textContent = `${Math.round(hw.gpu_power || 0)} W`;
  if (cpuUtilEl) cpuUtilEl.textContent = `${Math.round(hw.cpu || 0)}%`;
  if (ramEl) {
    const used = ((hw.ram_used || 0) / (1024 ** 3)).toFixed(1);
    const total = ((hw.ram_total || 0) / (1024 ** 3)).toFixed(1);
    ramEl.textContent = `${used} / ${total} GB`;
  }
}

// ------------------------------------------------ Tab 2: Laboratorio Sandbox (Playground)
function initSandboxTab() {
  // Sandbox selector
  const sbSelect = document.getElementById('sb-select');
  if (sbSelect) {
    sbSelect.addEventListener('change', (e) => {
      state.activeSandbox = e.target.value;
      state.activeSession = null;
      loadSandboxData();
    });
  }

  // Nuova Sandbox Button
  const btnNewSandbox = document.getElementById('btn-new-sandbox');
  if (btnNewSandbox) {
    btnNewSandbox.addEventListener('click', () => {
      const modal = document.getElementById('modal-new-sandbox');
      if (modal) modal.classList.add('open');
    });
  }

  // Nuova Sessione Button
  const btnNewSession = document.getElementById('btn-new-session');
  if (btnNewSession) {
    btnNewSession.addEventListener('click', () => {
      state.activeSession = null;
      clearChatView();
      const titleEl = document.getElementById('chat-session-title');
      if (titleEl) titleEl.textContent = 'Nuova Sessione';
      showToast('Pronto per una nuova sessione di benchmark', 'info');
    });
  }

  // Clear Chat View
  const btnClearChat = document.getElementById('btn-clear-chat');
  if (btnClearChat) {
    btnClearChat.addEventListener('click', clearChatView);
  }

  // Sessions search input
  const searchSessions = document.getElementById('sessions-search-input');
  if (searchSessions) {
    searchSessions.addEventListener('input', (e) => {
      filterSessionsList(e.target.value);
    });
  }

  // Drawer navigation tabs
  const drawerTabs = document.querySelectorAll('.drawer-tab');
  drawerTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const dtab = tab.dataset.dtab;
      state.activeDrawerTab = dtab;
      drawerTabs.forEach((t) => t.classList.toggle('active', t.dataset.dtab === dtab));
      document.querySelectorAll('.drawer-tab-content').forEach((p) => {
        p.classList.toggle('active', p.id === `drawer-tab-${dtab}`);
      });
      if (dtab === 'files') loadWorkspaceFiles('');
    });
  });

  // Drawer: Save System Prompt & Sampling Config
  const btnSaveConfig = document.getElementById('btn-save-sandbox-config');
  if (btnSaveConfig) {
    btnSaveConfig.addEventListener('click', saveSandboxConfig);
  }

  // Sliders value listeners
  const tempSlider = document.getElementById('param-temp');
  const tempVal = document.getElementById('val-temp');
  if (tempSlider && tempVal) {
    tempSlider.addEventListener('input', () => {
      tempVal.textContent = tempSlider.value;
    });
  }

  const toppSlider = document.getElementById('param-topp');
  const toppVal = document.getElementById('val-topp');
  if (toppSlider && toppVal) {
    toppSlider.addEventListener('input', () => {
      toppVal.textContent = toppSlider.value;
    });
  }

  // Drawer: Tools Tab
  const btnApplyTools = document.getElementById('btn-save-tools');
  if (btnApplyTools) {
    btnApplyTools.addEventListener('click', applyToolsSelection);
  }

  const btnSelectAllTools = document.getElementById('btn-select-all-tools');
  if (btnSelectAllTools) {
    btnSelectAllTools.addEventListener('click', () => toggleAllToolCheckboxes(true));
  }

  const btnDeselectAllTools = document.getElementById('btn-deselect-all-tools');
  if (btnDeselectAllTools) {
    btnDeselectAllTools.addEventListener('click', () => toggleAllToolCheckboxes(false));
  }

  const toolsFilter = document.getElementById('tools-search-input');
  if (toolsFilter) {
    toolsFilter.addEventListener('input', (e) => filterToolsList(e.target.value));
  }

  // Drawer: Files Tab Refresh
  const btnRefreshFiles = document.getElementById('btn-refresh-files');
  if (btnRefreshFiles) {
    btnRefreshFiles.addEventListener('click', () => loadWorkspaceFiles(state.currentWorkspacePath));
  }

  // Run Benchmark (REACT Loop)
  const btnRunBenchmark = document.getElementById('btn-run-benchmark');
  if (btnRunBenchmark) {
    btnRunBenchmark.addEventListener('click', executeBenchmarkRun);
  }

  // Send Single Turn Chat
  const btnSendChat = document.getElementById('btn-send-chat');
  if (btnSendChat) {
    btnSendChat.addEventListener('click', executeSingleTurnChat);
  }

  // Keyboard shortcut Ctrl+Enter on prompt textarea
  const promptInput = document.getElementById('chat-prompt-input');
  if (promptInput) {
    promptInput.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
        e.preventDefault();
        executeBenchmarkRun();
      }
    });
  }
}

async function loadSandboxes() {
  try {
    const res = await api.get('/api/sandboxes');
    state.sandboxes = res.sandboxes || [];
    const select = document.getElementById('sb-select');
    if (!select) return;

    select.innerHTML = '';
    if (state.sandboxes.length === 0) {
      // Auto-create default sandbox if none exist
      try {
        const createRes = await api.post('/api/sandboxes/create', { sandbox_id: 'sb_default' });
        state.sandboxes = [createRes.sandbox];
      } catch (err) {}
    }

    state.sandboxes.forEach((sb) => {
      const opt = document.createElement('option');
      opt.value = sb.sandbox_id;
      opt.textContent = `${sb.sandbox_id} (${sb.source_agent || 'Default'})`;
      select.appendChild(opt);
    });

    if (state.sandboxes.length > 0) {
      if (!state.sandboxes.some((s) => s.sandbox_id === state.activeSandbox)) {
        state.activeSandbox = state.sandboxes[0].sandbox_id;
      }
      select.value = state.activeSandbox;
    }

    await loadSandboxData();
  } catch (err) {}
}

async function loadSandboxData() {
  if (!state.activeSandbox) return;
  // Update header badges
  const sbBadge = document.getElementById('chat-sandbox-badge');
  const mdlBadge = document.getElementById('chat-model-badge');
  if (sbBadge) sbBadge.textContent = state.activeSandbox;
  if (mdlBadge) mdlBadge.textContent = state.activeModel;

  await Promise.allSettled([
    loadSandboxConfig(),
    loadSandboxSessions(),
    loadWorkspaceFiles(''),
  ]);
}

async function loadSandboxConfig() {
  try {
    const res = await api.get(`/api/sandboxes/${state.activeSandbox}/config`);
    const sysPrompt = document.getElementById('drawer-sys-prompt');
    const tempSlider = document.getElementById('param-temp');
    const tempVal = document.getElementById('val-temp');
    const toppSlider = document.getElementById('param-topp');
    const toppVal = document.getElementById('val-topp');
    const maxTokInput = document.getElementById('param-maxtok');
    const maxIterInput = document.getElementById('param-maxiter');

    if (sysPrompt) sysPrompt.value = res.system_prompt || '';
    const params = res.parameters || {};
    if (tempSlider && params.temperature !== undefined) {
      tempSlider.value = params.temperature;
      if (tempVal) tempVal.textContent = params.temperature;
    }
    if (toppSlider && params.top_p !== undefined) {
      toppSlider.value = params.top_p;
      if (toppVal) toppVal.textContent = params.top_p;
    }
    if (maxTokInput && params.max_tokens) maxTokInput.value = params.max_tokens;
    if (maxIterInput && params.max_iterations) maxIterInput.value = params.max_iterations;

    state.activeToolsSet = new Set(res.tools || []);
    renderToolsCheckboxes();
  } catch (err) {}
}

async function saveSandboxConfig() {
  try {
    const sysPrompt = document.getElementById('drawer-sys-prompt')?.value || '';
    const temp = parseFloat(document.getElementById('param-temp')?.value || '0.7');
    const topp = parseFloat(document.getElementById('param-topp')?.value || '1.0');
    const maxTok = parseInt(document.getElementById('param-maxtok')?.value || '4096', 10);
    const maxIter = parseInt(document.getElementById('param-maxiter')?.value || '25', 10);

    const payload = {
      system_prompt: sysPrompt,
      parameters: {
        temperature: temp,
        top_p: topp,
        max_tokens: maxTok,
        max_iterations: maxIter,
      },
    };

    await api.post(`/api/sandboxes/${state.activeSandbox}/config`, payload);
    showToast('Configurazione Sandbox salvata!', 'success');
  } catch (err) {
    showToast(`Errore salvataggio config: ${err.message}`, 'error');
  }
}

// ------------------------------------------------ Sessions Listing & Loading
async function loadSandboxSessions() {
  try {
    const res = await api.get(`/api/sandboxes/${state.activeSandbox}/sessions`);
    state.sessions = res.sessions || [];
    renderSessionsList(state.sessions);
  } catch (err) {
    state.sessions = [];
    renderSessionsList([]);
  }
}

function renderSessionsList(sessions) {
  const container = document.getElementById('sessions-list-container');
  if (!container) return;
  container.innerHTML = '';

  if (sessions.length === 0) {
    container.innerHTML = '<div style="padding:16px;text-align:center;color:var(--text-dim);font-size:12px;">Nessun benchmark salvato</div>';
    return;
  }

  sessions.forEach((s) => {
    const item = document.createElement('div');
    item.className = `session-item ${state.activeSession === s.name ? 'active' : ''}`;
    const dateStr = s.modified_at ? new Date(s.modified_at).toLocaleTimeString() : '';
    item.innerHTML = `
      <div class="session-item-name">${escapeHtml(s.name)}</div>
      <div class="session-item-meta">
        <span>${formatBytes(s.size)}</span>
        <span>${dateStr}</span>
      </div>
    `;
    item.addEventListener('click', () => loadSavedSession(s.name));
    container.appendChild(item);
  });
}

function filterSessionsList(query) {
  const q = (query || '').toLowerCase().trim();
  const filtered = state.sessions.filter((s) => s.name.toLowerCase().includes(q));
  renderSessionsList(filtered);
}

async function loadSavedSession(sessionName) {
  try {
    state.activeSession = sessionName;
    document.querySelectorAll('.session-item').forEach((el) => {
      el.classList.toggle('active', el.querySelector('.session-item-name')?.textContent === sessionName);
    });

    const titleEl = document.getElementById('chat-session-title');
    if (titleEl) titleEl.textContent = sessionName;

    const sessionData = await api.get(`/api/sandboxes/${state.activeSandbox}/sessions/${sessionName}`);
    renderFullSessionTranscription(sessionData);
    showToast(`Caricato benchmark: ${sessionName}`, 'info');
  } catch (err) {
    showToast(`Errore caricamento benchmark: ${err.message}`, 'error');
  }
}

// ------------------------------------------------ Chat & Tool Execution Bubble Rendering
function clearChatView() {
  const stream = document.getElementById('messages-stream');
  const emptyState = document.getElementById('chat-empty-state');
  if (stream) stream.innerHTML = '';
  if (emptyState) emptyState.style.display = 'flex';
}

function renderFullSessionTranscription(data) {
  clearChatView();
  const emptyState = document.getElementById('chat-empty-state');
  if (emptyState) emptyState.style.display = 'none';

  const stream = document.getElementById('messages-stream');
  if (!stream) return;

  const turns = data.transcription || [];
  if (turns.length === 0 && data.prompt) {
    appendUserMessage(data.prompt);
    if (data.final_response) {
      appendAssistantMessage(data.final_response, data.thinking || '', data.tool_calls || []);
    }
    return;
  }

  turns.forEach((turn) => {
    if (turn.role === 'user') {
      appendUserMessage(turn.content);
    } else if (turn.role === 'assistant') {
      appendAssistantMessage(turn.content, turn.thinking, turn.tool_calls);
    }
  });

  scrollChatToBottom();
}

function appendUserMessage(text) {
  const emptyState = document.getElementById('chat-empty-state');
  if (emptyState) emptyState.style.display = 'none';

  const stream = document.getElementById('messages-stream');
  if (!stream) return;

  const row = document.createElement('div');
  row.className = 'msg-row user';
  row.innerHTML = `
    <div class="msg-meta">Utente / Benchmark Runner</div>
    <div class="msg-bubble">${escapeHtml(text)}</div>
  `;
  stream.appendChild(row);
  scrollChatToBottom();
}

function appendAssistantMessage(content, thinking, toolCalls) {
  const emptyState = document.getElementById('chat-empty-state');
  if (emptyState) emptyState.style.display = 'none';

  const stream = document.getElementById('messages-stream');
  if (!stream) return;

  const row = document.createElement('div');
  row.className = 'msg-row assistant';

  let innerHtml = `<div class="msg-meta">CecioClaw Sandbox REACT Agent</div>`;
  innerHtml += `<div class="msg-bubble">`;

  // 1. Render Collapsible <think> Accordion if reasoning exists
  if (thinking && thinking.trim()) {
    innerHtml += `
      <details class="think-accordion" open>
        <summary class="think-summary">
          <span class="think-icon">🧠</span>
          <span class="think-label">Ragionamento Modello (Thinking)</span>
          <span class="think-arrow">▾</span>
        </summary>
        <div class="think-content">${escapeHtml(thinking)}</div>
      </details>
    `;
  }

  // 2. Render Interactive Tool Execution Bubbles
  if (Array.isArray(toolCalls) && toolCalls.length > 0) {
    toolCalls.forEach((call) => {
      const isSuccess = call.success !== false && !call.error;
      const toolName = call.tool || call.name || 'tool';
      const argsFormatted = JSON.stringify(call.args || call.parameters || {}, null, 2);
      const outputFormatted = typeof call.output === 'object'
        ? JSON.stringify(call.output, null, 2)
        : String(call.output || call.result || '');

      innerHtml += `
        <div class="tool-bubble ${isSuccess ? 'tool-success' : 'tool-error'}">
          <div class="tool-bubble-header" onclick="this.parentElement.classList.toggle('expanded')">
            <span class="tool-icon">🔧</span>
            <span class="tool-name">${escapeHtml(toolName)}</span>
            <span class="tool-badge ${isSuccess ? 'ok' : 'err'}">${isSuccess ? 'SUCCESS' : 'ERROR'}</span>
            <span class="tool-toggle-text">Dettagli I/O ▾</span>
          </div>
          <div class="tool-bubble-body">
            <div class="io-block">
              <span class="io-label">Parametri di Invocazione (Arguments):</span>
              <pre class="code-box">${escapeHtml(argsFormatted)}</pre>
            </div>
            <div class="io-block">
              <span class="io-label">Output Reale / Risultato Sandbox:</span>
              <pre class="code-box">${escapeHtml(outputFormatted)}</pre>
            </div>
          </div>
        </div>
      `;
    });
  }

  // 3. Render Assistant Response Body
  if (content && content.trim()) {
    innerHtml += `<div class="assistant-text">${escapeHtml(content).replace(/\n/g, '<br>')}</div>`;
  }

  innerHtml += `</div>`;
  row.innerHTML = innerHtml;
  stream.appendChild(row);
  scrollChatToBottom();
}

function scrollChatToBottom() {
  const container = document.getElementById('chat-messages-scroll');
  if (container) {
    container.scrollTop = container.scrollHeight;
  }
}

// ------------------------------------------------ Execution Handlers
async function executeBenchmarkRun() {
  const promptInput = document.getElementById('chat-prompt-input');
  const benchNameInput = document.getElementById('bench-name-input');
  const btnRun = document.getElementById('btn-run-benchmark');

  if (!promptInput) return;
  const prompt = promptInput.value.trim();
  if (!prompt) {
    showToast('Inserisci un prompt per il benchmark sandbox', 'error');
    return;
  }

  const benchName = (benchNameInput?.value || '').trim() || `bench_${Date.now()}`;
  appendUserMessage(prompt);
  promptInput.value = '';

  if (btnRun) {
    btnRun.disabled = true;
    btnRun.innerHTML = '<span>⚡ Esecuzione REACT in corso...</span>';
  }

  try {
    const payload = {
      prompt: prompt,
      benchmark_name: benchName,
      model: state.activeModel,
    };

    const res = await api.post(`/api/sandboxes/${state.activeSandbox}/run`, payload);
    renderFullSessionTranscription(res);
    state.activeSession = benchName;
    const titleEl = document.getElementById('chat-session-title');
    if (titleEl) titleEl.textContent = benchName;

    showToast(`Benchmark '${benchName}' completato con successo!`, 'success');
    // Refresh sessions & workspace files
    await Promise.allSettled([
      loadSandboxSessions(),
      loadWorkspaceFiles(state.currentWorkspacePath),
    ]);
  } catch (err) {
    appendAssistantMessage(`Errore durante l'esecuzione del benchmark: ${err.message}`, '', []);
    showToast(`Fallimento benchmark: ${err.message}`, 'error');
  } finally {
    if (btnRun) {
      btnRun.disabled = false;
      btnRun.innerHTML = '<span>Esegui Benchmark (REACT)</span>';
    }
  }
}

async function executeSingleTurnChat() {
  const promptInput = document.getElementById('chat-prompt-input');
  if (!promptInput) return;
  const prompt = promptInput.value.trim();
  if (!prompt) return;

  appendUserMessage(prompt);
  promptInput.value = '';

  try {
    const payload = {
      sandbox_id: state.activeSandbox,
      messages: [{ role: 'user', content: prompt }],
      model: state.activeModel,
    };
    const res = await api.post('/api/sandbox/chat', payload);
    appendAssistantMessage(res.content, res.thinking, res.tool_calls);
    await loadWorkspaceFiles(state.currentWorkspacePath);
  } catch (err) {
    appendAssistantMessage(`Errore chat sandbox: ${err.message}`, '', []);
    showToast(`Errore: ${err.message}`, 'error');
  }
}

// ------------------------------------------------ Drawer Tab B: Tools Switcher
async function loadToolsList() {
  try {
    const res = await api.get('/api/tools');
    state.tools = res.tools || [];
    renderToolsCheckboxes();
  } catch (err) {
    state.tools = [];
  }
}

function renderToolsCheckboxes(filterQuery = '') {
  const container = document.getElementById('tools-checkbox-list');
  if (!container) return;
  container.innerHTML = '';

  const q = filterQuery.toLowerCase().trim();
  const visibleTools = state.tools.filter((t) => t.name.toLowerCase().includes(q));

  if (visibleTools.length === 0) {
    container.innerHTML = '<div style="padding:12px;text-align:center;color:var(--text-dim);font-size:12px;">Nessun tool corrispondente</div>';
    return;
  }

  visibleTools.forEach((tool) => {
    const isChecked = state.activeToolsSet.has(tool.name);
    const item = document.createElement('label');
    item.className = 'tool-check-item';
    item.innerHTML = `
      <input type="checkbox" value="${escapeHtml(tool.name)}" ${isChecked ? 'checked' : ''}>
      <div class="tool-check-text">
        <span class="tool-check-name">${escapeHtml(tool.name)}</span>
        <span class="tool-check-desc">${escapeHtml(tool.description || 'Nessuna descrizione')}</span>
      </div>
    `;

    item.querySelector('input').addEventListener('change', (e) => {
      if (e.target.checked) {
        state.activeToolsSet.add(tool.name);
      } else {
        state.activeToolsSet.delete(tool.name);
      }
    });

    container.appendChild(item);
  });
}

function filterToolsList(query) {
  renderToolsCheckboxes(query);
}

function toggleAllToolCheckboxes(select) {
  if (select) {
    state.tools.forEach((t) => state.activeToolsSet.add(t.name));
  } else {
    state.activeToolsSet.clear();
  }
  renderToolsCheckboxes();
}

async function applyToolsSelection() {
  try {
    const toolsArr = Array.from(state.activeToolsSet);
    await api.post(`/api/sandboxes/${state.activeSandbox}/config`, { tools: toolsArr });
    showToast(`Tool applicati alla Sandbox (${toolsArr.length} attivi)`, 'success');
  } catch (err) {
    showToast(`Errore applicazione tool: ${err.message}`, 'error');
  }
}

// ------------------------------------------------ Drawer Tab C: Workspace File Explorer
async function loadWorkspaceFiles(path = '') {
  state.currentWorkspacePath = path;
  const breadcrumb = document.getElementById('files-breadcrumb');
  if (breadcrumb) {
    breadcrumb.textContent = path ? `/workspace/${path}` : '/workspace';
  }

  const container = document.getElementById('files-tree-list');
  if (!container) return;
  container.innerHTML = '<div style="padding:12px;color:var(--text-dim);font-size:12px;">Caricamento file...</div>';

  try {
    const url = `/api/sandboxes/${state.activeSandbox}/workspace/files?path=${encodeURIComponent(path)}`;
    const res = await api.get(url);
    container.innerHTML = '';

    // Up directory navigation
    if (path) {
      const upItem = document.createElement('div');
      upItem.className = 'file-tree-item';
      upItem.innerHTML = `<span class="file-icon">📁</span> <span class="file-name">.. (Livello superiore)</span>`;
      upItem.addEventListener('click', () => {
        const parts = path.split('/').filter(Boolean);
        parts.pop();
        loadWorkspaceFiles(parts.join('/'));
      });
      container.appendChild(upItem);
    }

    const files = res.files || [];
    if (files.length === 0 && !path) {
      container.innerHTML = '<div style="padding:12px;color:var(--text-dim);font-size:12px;">Workspace vuoto</div>';
      return;
    }

    files.forEach((file) => {
      const item = document.createElement('div');
      item.className = 'file-tree-item';
      const icon = file.is_dir ? '📁' : '📄';
      const sizeStr = file.is_dir ? '' : formatBytes(file.size);

      item.innerHTML = `
        <span class="file-icon">${icon}</span>
        <span class="file-name">${escapeHtml(file.name)}</span>
        <span class="file-size">${sizeStr}</span>
      `;

      item.addEventListener('click', () => {
        if (file.is_dir) {
          loadWorkspaceFiles(file.path);
        } else {
          viewWorkspaceFile(file.path);
        }
      });
      container.appendChild(item);
    });
  } catch (err) {
    container.innerHTML = `<div style="padding:12px;color:var(--accent-crimson);font-size:12px;">Errore explorer: ${escapeHtml(err.message)}</div>`;
  }
}

async function viewWorkspaceFile(filePath) {
  try {
    const res = await api.get(`/api/sandboxes/${state.activeSandbox}/workspace/file?path=${encodeURIComponent(filePath)}`);
    const modal = document.getElementById('modal-file-preview');
    const pathEl = document.getElementById('file-preview-path');
    const codeEl = document.getElementById('file-preview-code');

    if (pathEl) pathEl.textContent = `${res.path} (${formatBytes(res.size)})`;
    if (codeEl) codeEl.textContent = res.content || '';
    if (modal) modal.classList.add('open');
  } catch (err) {
    showToast(`Errore lettura file: ${err.message}`, 'error');
  }
}

// ------------------------------------------------ Tab 3: Model Library & HF Downloader
function initModelsTab() {
  // HuggingFace Download Form
  const btnDownload = document.getElementById('btn-download-model');
  if (btnDownload) {
    btnDownload.addEventListener('click', initiateHFDownload);
  }

  // Inspector Nav Tabs
  const itabs = document.querySelectorAll('.inspector-tab');
  itabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const itab = tab.dataset.itab;
      state.activeInspectorTab = itab;
      itabs.forEach((t) => t.classList.toggle('active', t.dataset.itab === itab));
      document.querySelectorAll('.inspector-content').forEach((p) => {
        p.classList.toggle('active', p.id === `inspector-panel-${itab}`);
      });
    });
  });

  // Hot-Swap Button in Inspector
  const btnHotswap = document.getElementById('btn-inspector-hotswap');
  if (btnHotswap) {
    btnHotswap.addEventListener('click', executeModelHotSwap);
  }

  // Test Inference Button in Inspector
  const btnTestInfer = document.getElementById('btn-test-infer');
  if (btnTestInfer) {
    btnTestInfer.addEventListener('click', executeTestInference);
  }
}

async function loadModelsCatalog() {
  try {
    const res = await api.get('/api/models');
    state.models = res.models || [];
    renderModelsCatalog(state.models);

    if (state.models.length > 0 && !state.selectedCatalogModel) {
      selectCatalogModel(state.models[0]);
    }
  } catch (err) {
    state.models = [];
  }
}

function renderModelsCatalog(models) {
  const container = document.getElementById('models-catalog-list');
  if (!container) return;
  container.innerHTML = '';

  if (models.length === 0) {
    container.innerHTML = '<div style="padding:16px;text-align:center;color:var(--text-dim);">Nessun file .gguf trovato nella cartella models/</div>';
    return;
  }

  models.forEach((m) => {
    const item = document.createElement('div');
    const isSelected = state.selectedCatalogModel && state.selectedCatalogModel.key === m.key;
    item.className = `model-catalog-item ${isSelected ? 'active' : ''}`;

    const sizeStr = m.size_bytes ? formatBytes(m.size_bytes) : '';
    const quant = m.quantization || 'GGUF';
    const arch = m.architecture || 'llama';

    item.innerHTML = `
      <div class="model-item-top">
        <span class="model-item-title">${escapeHtml(m.name || m.key)}</span>
        <div class="model-item-badges">
          <span class="badge-tag">${escapeHtml(quant)}</span>
          <span class="badge-model">${escapeHtml(arch)}</span>
        </div>
      </div>
      <div class="model-item-sub">
        <span>Dimensione: ${sizeStr}</span> · <span>Context: ${m.context_length || 32768}</span>
      </div>
    `;

    item.addEventListener('click', () => selectCatalogModel(m));
    container.appendChild(item);
  });
}

function selectCatalogModel(model) {
  state.selectedCatalogModel = model;
  document.querySelectorAll('.model-catalog-item').forEach((el) => {
    el.classList.toggle('active', el.querySelector('.model-item-title')?.textContent === (model.name || model.key));
  });

  // Render Inspector panels
  const infoKey = document.getElementById('insp-info-key');
  const infoArch = document.getElementById('insp-info-arch');
  const infoQuant = document.getElementById('insp-info-quant');
  const infoSize = document.getElementById('insp-info-size');
  const infoCtx = document.getElementById('insp-info-ctx');
  const infoPath = document.getElementById('insp-info-path');

  if (infoKey) infoKey.textContent = model.key;
  if (infoArch) infoArch.textContent = model.architecture || 'llama';
  if (infoQuant) infoQuant.textContent = model.quantization || 'Q4_K_M';
  if (infoSize) infoSize.textContent = model.size_bytes ? formatBytes(model.size_bytes) : '--';
  if (infoCtx) infoCtx.textContent = `${model.context_length || 32768} tokens`;
  if (infoPath) infoPath.textContent = model.path || `models/${model.filename || ''}`;
}

async function executeModelHotSwap() {
  if (!state.selectedCatalogModel) {
    showToast('Seleziona prima un modello dal catalogo', 'error');
    return;
  }

  const gpuLayers = parseInt(document.getElementById('load-gpu-layers')?.value || '99', 10);
  const ctxSize = parseInt(document.getElementById('load-ctx-size')?.value || '32768', 10);
  const flashAttn = document.getElementById('load-flash-attn')?.checked || false;

  const btnHotswap = document.getElementById('btn-inspector-hotswap');
  if (btnHotswap) {
    btnHotswap.disabled = true;
    btnHotswap.textContent = 'Caricamento / Hot-Swap in corso...';
  }

  try {
    const payload = {
      model: state.selectedCatalogModel.key,
      load_params: {
        n_gpu_layers: gpuLayers,
        ctx_size: ctxSize,
        flash_attn: flashAttn,
      },
    };

    const res = await api.post('/api/models/load', payload);
    state.activeModel = res.new_model || state.selectedCatalogModel.key;
    const hdrModel = document.getElementById('hdr-active-model');
    if (hdrModel) hdrModel.textContent = state.activeModel;

    updateMasterSwitchUI('ACTIVE');
    showToast(`Modello '${state.activeModel}' caricato con successo (${res.duration_seconds || 0}s)`, 'success');
  } catch (err) {
    showToast(`Errore hot-swap: ${err.message}`, 'error');
  } finally {
    if (btnHotswap) {
      btnHotswap.disabled = false;
      btnHotswap.textContent = '🚀 Carica / Hot-Swap Questo Modello';
    }
  }
}

async function executeTestInference() {
  const promptEl = document.getElementById('test-prompt-input');
  const outputEl = document.getElementById('test-output-box');
  const statEl = document.getElementById('test-stat-speed');
  const btnSend = document.getElementById('btn-test-infer');

  if (!promptEl || !promptEl.value.trim()) return;
  const prompt = promptEl.value.trim();

  if (outputEl) outputEl.textContent = 'Elaborazione in corso...';
  if (btnSend) btnSend.disabled = true;

  const startTime = performance.now();
  try {
    const res = await api.post('/api/chat', {
      model: state.selectedCatalogModel ? state.selectedCatalogModel.key : state.activeModel,
      messages: [{ role: 'user', content: prompt }],
    });

    const elapsedSec = (performance.now() - startTime) / 1000;
    const tokens = res.usage ? res.usage.completion_tokens : 0;
    const speed = elapsedSec > 0 && tokens > 0 ? (tokens / elapsedSec).toFixed(1) : '--';

    if (outputEl) outputEl.textContent = res.content || res.rendered_text || '';
    if (statEl) statEl.textContent = `${speed} tok/s (${elapsedSec.toFixed(2)}s)`;
  } catch (err) {
    if (outputEl) outputEl.textContent = `Errore inferenza: ${err.message}`;
  } finally {
    if (btnSend) btnSend.disabled = false;
  }
}

async function initiateHFDownload() {
  const repoIdInput = document.getElementById('hf-repo-id');
  const filenameInput = document.getElementById('hf-filename');
  const urlInput = document.getElementById('hf-url');
  const btnDownload = document.getElementById('btn-download-model');
  const progressWrap = document.getElementById('download-progress-wrap');
  const progressBar = document.getElementById('download-progress-bar');
  const progressText = document.getElementById('download-progress-text');

  const repoId = (repoIdInput?.value || '').trim();
  const filename = (filenameInput?.value || '').trim();
  const url = (urlInput?.value || '').trim();

  if (!repoId && !filename && !url) {
    showToast('Specifica Repo ID & Nome File oppure URL diretto', 'error');
    return;
  }

  if (btnDownload) btnDownload.disabled = true;
  if (progressWrap) progressWrap.classList.add('active');
  if (progressBar) progressBar.style.width = '10%';
  if (progressText) progressText.textContent = 'Avvio download...';

  try {
    const res = await api.post('/api/models/download', {
      repo_id: repoId,
      filename: filename,
      url: url,
    });

    const taskId = res.task_id;
    // Poll download status
    const pollInterval = setInterval(async () => {
      try {
        const task = await api.get(`/api/models/downloads/${taskId}`);
        const pct = task.progress_pct || 0;
        if (progressBar) progressBar.style.width = `${pct}%`;
        if (progressText) {
          progressText.textContent = `${task.status} (${pct}%) — ${task.filename}`;
        }

        if (task.status === 'completed' || task.status === 'failed') {
          clearInterval(pollInterval);
          if (btnDownload) btnDownload.disabled = false;
          if (task.status === 'completed') {
            showToast(`Download completato: ${task.filename}`, 'success');
            loadModelsCatalog();
          } else {
            showToast(`Download fallito`, 'error');
          }
        }
      } catch (e) {
        clearInterval(pollInterval);
        if (btnDownload) btnDownload.disabled = false;
      }
    }, 1500);
  } catch (err) {
    showToast(`Errore avvio download: ${err.message}`, 'error');
    if (btnDownload) btnDownload.disabled = false;
  }
}

// ------------------------------------------------ Model Quick Switcher Modal (Ctrl+L)
function initQuickSwitcherModal() {
  const modal = document.getElementById('modal-quick-switcher');
  const searchInput = document.getElementById('quick-model-search');
  const btnClose = document.getElementById('btn-close-quick-modal');

  if (btnClose) {
    btnClose.addEventListener('click', closeQuickModelModal);
  }

  if (searchInput) {
    searchInput.addEventListener('input', (e) => {
      renderQuickModelsList(e.target.value);
    });
  }

  // Global keydown listeners for shortcuts
  document.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'l') {
      e.preventDefault();
      openQuickModelModal();
    }
    if (e.key === 'Escape') {
      closeQuickModelModal();
      closeNewSandboxModal();
      closeFilePreviewModal();
    }
  });

  // Nuova Sandbox modal handlers
  const btnCloseSandboxModal = document.getElementById('btn-close-sandbox-modal');
  if (btnCloseSandboxModal) {
    btnCloseSandboxModal.addEventListener('click', closeNewSandboxModal);
  }

  const btnConfirmCreateSandbox = document.getElementById('btn-confirm-create-sandbox');
  if (btnConfirmCreateSandbox) {
    btnConfirmCreateSandbox.addEventListener('click', async () => {
      const idInput = document.getElementById('new-sandbox-id-input');
      const sbId = (idInput?.value || '').trim();
      if (!sbId) {
        showToast('Inserisci un ID per la Sandbox', 'error');
        return;
      }
      try {
        await api.post('/api/sandboxes/create', { sandbox_id: sbId });
        showToast(`Sandbox '${sbId}' creata!`, 'success');
        closeNewSandboxModal();
        await loadSandboxes();
        state.activeSandbox = sbId;
        const select = document.getElementById('sb-select');
        if (select) select.value = sbId;
        loadSandboxData();
      } catch (err) {
        showToast(`Errore creazione sandbox: ${err.message}`, 'error');
      }
    });
  }

  // File preview modal close
  const btnCloseFilePreview = document.getElementById('btn-close-file-preview');
  if (btnCloseFilePreview) {
    btnCloseFilePreview.addEventListener('click', closeFilePreviewModal);
  }
}

function openQuickModelModal() {
  const modal = document.getElementById('modal-quick-switcher');
  const searchInput = document.getElementById('quick-model-search');
  if (modal) modal.classList.add('open');
  if (searchInput) {
    searchInput.value = '';
    setTimeout(() => searchInput.focus(), 50);
  }
  renderQuickModelsList('');
}

function closeQuickModelModal() {
  const modal = document.getElementById('modal-quick-switcher');
  if (modal) modal.classList.remove('open');
}

function closeNewSandboxModal() {
  const modal = document.getElementById('modal-new-sandbox');
  if (modal) modal.classList.remove('open');
}

function closeFilePreviewModal() {
  const modal = document.getElementById('modal-file-preview');
  if (modal) modal.classList.remove('open');
}

function renderQuickModelsList(query) {
  const container = document.getElementById('quick-model-list');
  if (!container) return;
  container.innerHTML = '';

  const q = (query || '').toLowerCase().trim();
  const filtered = state.models.filter((m) => (m.name || m.key).toLowerCase().includes(q));

  if (filtered.length === 0) {
    container.innerHTML = '<div style="padding:16px;text-align:center;color:var(--text-dim);">Nessun modello trovato</div>';
    return;
  }

  filtered.forEach((m) => {
    const item = document.createElement('div');
    const isCurrent = m.key === state.activeModel;
    item.className = `quick-model-item ${isCurrent ? 'selected' : ''}`;
    item.innerHTML = `
      <span style="font-family:var(--font-mono);font-weight:600;">${escapeHtml(m.name || m.key)}</span>
      <span class="badge-tag">${escapeHtml(m.quantization || 'GGUF')}</span>
    `;

    item.addEventListener('click', async () => {
      try {
        await api.post('/api/models/load', { model: m.key });
        state.activeModel = m.key;
        const hdrModel = document.getElementById('hdr-active-model');
        if (hdrModel) hdrModel.textContent = m.key;
        updateMasterSwitchUI('ACTIVE');
        closeQuickModelModal();
        showToast(`Passato al modello: ${m.key}`, 'success');
      } catch (err) {
        showToast(`Errore switch modello: ${err.message}`, 'error');
      }
    });

    container.appendChild(item);
  });
}
