/**
 * CecioClaw Web Station SPA — Pure Vanilla ES2022 Reactive Client
 * Port 8055 | Zero npm build
 */

// ------------------------------------------------ State Management
const state = {
  activeTab: 'hub',
  activeSandbox: 'sb_default',
  activeSession: null,
  activeDrawerTab: 'prompt',
  models: [],
  defaultModel: '',
  activeModel: '',
  sandboxes: [],
  sessions: [],
  tools: [],
  toolsLoaded: false,
  activeToolsSet: new Set(),
  currentWorkspacePath: '',
  activeAgent: null,
  agents: [],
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
  initHubTab();
  initAgentChatTab();
  initSandboxTab();
  initModals();
  initSSE();

  refreshAllData();
});

async function refreshAllData() {
  await Promise.allSettled([
    loadHubOverview(),
    loadSandboxes(),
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

  if (tabId === 'hub') loadHubOverview();
  if (tabId === 'chat') loadAgentChatList();
  if (tabId === 'sandbox') loadSandboxData();
}

// ------------------------------------------------ Real-time SSE
function initSSE() {
  try {
    const evtSource = new EventSource('/api/events');
    evtSource.addEventListener('connected', () => {
      state.sseConnected = true;
    });
    evtSource.onerror = () => {
      state.sseConnected = false;
    };
  } catch (err) {
    state.sseConnected = false;
  }
}

// ------------------------------------------------ Tab 1: Hub CecioClaw
function initHubTab() {
  const refreshHubBtn = document.getElementById('btn-refresh-hub');
  if (refreshHubBtn) {
    refreshHubBtn.addEventListener('click', () => loadHubOverview());
  }
}

async function loadHubOverview() {
  try {
    const hub = await api.get('/api/hub');

    const daemon = hub.daemon || {};
    const kernel = hub.kernel || {};
    const scheduler = hub.scheduler || {};

    state.defaultModel = hub.default_model || '';
    state.models = hub.models || [];
    if (!state.activeModel && state.defaultModel) {
      state.activeModel = state.defaultModel;
    }
    populateSandboxModelSelect();

    // Header indicators
    const hdrDaemon = document.getElementById('hdr-daemon-status');
    if (hdrDaemon) {
      hdrDaemon.textContent = daemon.connected
        ? `Demone: ONLINE (${daemon.transport || 'ipc'})`
        : 'Demone: OFFLINE';
      hdrDaemon.className = `badge-status ${daemon.connected ? 'online' : 'standby'}`;
    }
    const hdrDefaultModel = document.getElementById('hdr-default-model');
    if (hdrDefaultModel) {
      hdrDefaultModel.textContent = state.defaultModel || '--';
    }

    // Kernel & Daemon Cards
    const daemonBadge = document.getElementById('hub-daemon-badge');
    const daemonTransport = document.getElementById('hub-daemon-transport');
    if (daemonBadge) {
      daemonBadge.textContent = daemon.connected ? 'ONLINE' : 'OFFLINE';
      daemonBadge.className = `badge-status ${daemon.connected ? 'online' : 'standby'}`;
    }
    if (daemonTransport) {
      daemonTransport.textContent = daemon.transport || 'disconnected';
    }

    const pidEl = document.getElementById('hub-pid');
    const uptimeEl = document.getElementById('hub-uptime');
    const memEl = document.getElementById('hub-memory');
    if (pidEl) pidEl.textContent = kernel.pid || '--';
    if (uptimeEl) {
      const up = kernel.uptime_seconds || 0;
      const m = Math.floor(up / 60);
      const s = Math.floor(up % 60);
      uptimeEl.textContent = `${m}m ${s}s`;
    }
    if (memEl) memEl.textContent = `${kernel.memory_rss_mb || 0} MB`;

    const agentEl = document.getElementById('hub-default-agent');
    const modelSubEl = document.getElementById('hub-default-model');
    if (agentEl) agentEl.textContent = hub.default_agent || 'default';
    if (modelSubEl) modelSubEl.textContent = hub.default_model || '--';

    const sbCountEl = document.getElementById('hub-sandboxes-count');
    if (sbCountEl) sbCountEl.textContent = String(hub.sandboxes_count ?? 0);

    // Agents Grid
    renderHubAgentsGrid(hub.agents || [], hub.default_agent);

    // Channels
    const chList = (hub.channels && hub.channels.channels) || [];
    chList.forEach((ch) => {
      const badge = document.getElementById(`hub-ch-${ch.name}-badge`);
      const detail = document.getElementById(`hub-ch-${ch.name}-detail`);
      if (badge) {
        badge.textContent = String(ch.status || '').toUpperCase();
        badge.className = `badge-status ${String(ch.status || '').toLowerCase()}`;
      }
      if (detail) {
        if (ch.name === 'web') detail.textContent = `Porta ${ch.port} · ${ch.active_sse || 0} SSE`;
        if (ch.name === 'telegram') {
          detail.textContent = ch.configured
            ? `Token configurato (${ch.bots_count || 1} bot) · Polling`
            : 'Non configurato';
        }
        if (ch.name === 'cli') detail.textContent = 'Client TTY via IPC demone';
      }
    });

    // Scheduler & Recent Activity
    const routinesEl = document.getElementById('hub-routines-count');
    const hbStateEl = document.getElementById('hub-heartbeat-state');
    const hbDetailEl = document.getElementById('hub-heartbeat-detail');
    const timersEl = document.getElementById('hub-timers-count');
    const lastRunEl = document.getElementById('hub-last-run');
    const lastRunDetailEl = document.getElementById('hub-last-run-detail');

    if (routinesEl) {
      routinesEl.textContent = `${scheduler.routines_enabled || 0} / ${scheduler.routines_total || 0}`;
    }
    if (hbStateEl) {
      hbStateEl.textContent = scheduler.heartbeat_enabled ? 'ATTIVO' : 'OFF';
    }
    if (hbDetailEl) {
      hbDetailEl.textContent = `${scheduler.heartbeat_agents || 0} agenti abilitati`;
    }
    if (timersEl) {
      timersEl.textContent = String(scheduler.timers_active || 0);
    }

    const activeRun = hub.active_run;
    const recentRuns = hub.recent_runs || [];
    if (activeRun) {
      if (lastRunEl) lastRunEl.textContent = activeRun.run_dir || '--';
      if (lastRunDetailEl) {
        lastRunDetailEl.textContent = `${activeRun.agent || 'agente'} · ${activeRun.turns_count || 0} turni (${activeRun.modified_seconds_ago || 0}s fa)`;
      }
    } else if (recentRuns.length > 0) {
      const newest = recentRuns[0];
      if (lastRunEl) lastRunEl.textContent = newest.run_dir || '--';
      if (lastRunDetailEl) {
        lastRunDetailEl.textContent = `${newest.turns_count || 0} turni (${newest.modified_seconds_ago || 0}s fa)`;
      }
    } else {
      if (lastRunEl) lastRunEl.textContent = '--';
      if (lastRunDetailEl) lastRunDetailEl.textContent = 'Nessun run recente';
    }
  } catch (err) {
    showToast(`Errore caricamento Hub: ${err.message}`, 'error');
  }
}

function renderHubAgentsGrid(agents, defaultAgent) {
  const grid = document.getElementById('hub-agents-grid');
  if (!grid) return;
  grid.innerHTML = '';

  if (!agents || agents.length === 0) {
    grid.innerHTML = '<div class="hub-card"><div class="hub-stat-sub">Nessun agente configurato in config.yaml</div></div>';
    return;
  }

  agents.forEach((ag) => {
    const card = document.createElement('div');
    card.className = 'hub-card';
    const isDefault = ag.name === defaultAgent;
    const modelLabel = ag.model || ag.model_id || state.defaultModel || '--';
    const fbLabel = ag.fallback_model ? ` · Fallback: ${escapeHtml(ag.fallback_model)}` : '';
    const toolsCount = ag.tools_count ?? 0;

    card.innerHTML = `
      <div class="hub-card-header">
        <span class="hub-card-title">${escapeHtml(ag.name)}</span>
        <span class="badge-tag">${isDefault ? 'DEFAULT' : `${toolsCount} tool`}</span>
      </div>
      <div class="hub-stat-value" style="font-size: 15px; font-family: var(--font-mono); word-break: break-all;">${escapeHtml(modelLabel)}</div>
      <div class="hub-stat-sub" style="display:flex; justify-content:space-between; align-items:center; gap:8px; margin-top:6px;">
        <span>${toolsCount} tool${fbLabel}</span>
        <button class="btn-xs btn-primary hub-open-chat-btn">Apri Chat</button>
      </div>
    `;

    card.querySelector('.hub-open-chat-btn')?.addEventListener('click', () => {
      state.activeAgent = ag.name;
      switchTab('chat');
    });

    grid.appendChild(card);
  });
}

// ------------------------------------------------ Tab 2: Chat Agenti (Canale Web)
function initAgentChatTab() {
  const selectEl = document.getElementById('agent-chat-select');
  const refreshBtn = document.getElementById('btn-refresh-agent-chat');
  const sendBtn = document.getElementById('btn-send-agent-chat');
  const inputEl = document.getElementById('agent-chat-input');

  if (selectEl) {
    selectEl.addEventListener('change', async () => {
      state.activeAgent = selectEl.value || null;
      if (state.activeAgent) {
        await loadAgentChatHistory(state.activeAgent);
      }
    });
  }

  if (refreshBtn) {
    refreshBtn.addEventListener('click', () => loadAgentChatList());
  }

  if (sendBtn) {
    sendBtn.addEventListener('click', () => sendAgentChatMessage());
  }

  if (inputEl) {
    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        sendAgentChatMessage();
      }
    });
  }
}

async function loadAgentChatList() {
  const selectEl = document.getElementById('agent-chat-select');
  const statusEl = document.getElementById('agent-chat-status');
  if (!selectEl) return;

  try {
    const res = await api.get('/api/agents');
    const agents = res.agents || [];
    state.agents = agents;

    if (statusEl) {
      if (res.daemon_connected) {
        statusEl.textContent = res.transport === 'ipc' ? 'demone IPC connesso' : 'demone connesso';
      } else {
        statusEl.textContent = 'demone non connesso';
      }
    }

    const prevSelected = state.activeAgent;
    selectEl.innerHTML = '';
    if (agents.length === 0) {
      const opt = document.createElement('option');
      opt.value = '';
      opt.textContent = 'Nessun agente';
      selectEl.appendChild(opt);
      state.activeAgent = null;
      return;
    }

    agents.forEach((ag) => {
      const opt = document.createElement('option');
      opt.value = ag.name;
      opt.textContent = ag.model_id && ag.model_id !== '?' ? `${ag.name} (${ag.model_id})` : ag.name;
      selectEl.appendChild(opt);
    });

    const stillExists = agents.some((a) => a.name === prevSelected);
    state.activeAgent = stillExists ? prevSelected : (res.default_agent || agents[0].name);
    selectEl.value = state.activeAgent;
    if (state.activeAgent) {
      await loadAgentChatHistory(state.activeAgent);
    }
  } catch (err) {
    if (statusEl) statusEl.textContent = 'errore caricamento';
    showToast(`Errore lista agenti: ${err.message}`, 'error');
  }
}

async function loadAgentChatHistory(agentName) {
  const stream = document.getElementById('agent-chat-messages');
  const emptyEl = document.getElementById('agent-chat-empty');
  if (!stream) return;

  stream.innerHTML = '';
  try {
    const res = await api.get(`/api/agents/${encodeURIComponent(agentName)}/history?limit=50`);
    const messages = res.messages || [];
    if (messages.length === 0) {
      if (emptyEl) emptyEl.style.display = '';
      return;
    }
    if (emptyEl) emptyEl.style.display = 'none';
    messages.forEach((msg) => {
      appendAgentChatBubble(msg.role === 'user' ? 'user' : 'assistant', msg.content || '', [], msg.channel || '');
    });
  } catch (err) {
    if (emptyEl) emptyEl.style.display = '';
  }
}

function appendAgentChatBubble(role, text, actions = [], channelLabel = '') {
  const stream = document.getElementById('agent-chat-messages');
  const emptyEl = document.getElementById('agent-chat-empty');
  const scrollBox = document.getElementById('agent-chat-scroll');
  if (!stream) return;
  if (emptyEl) emptyEl.style.display = 'none';

  const row = document.createElement('div');
  row.className = `msg-row ${role === 'user' ? 'user' : 'assistant'}`;

  const meta = document.createElement('div');
  meta.className = 'msg-meta';
  if (role === 'user') {
    meta.textContent = channelLabel ? `Utente (${channelLabel})` : 'Utente (web)';
  } else {
    meta.textContent = state.activeAgent ? `${state.activeAgent}` : 'Agente';
  }
  row.appendChild(meta);

  const bubble = document.createElement('div');
  bubble.className = 'msg-bubble';
  const bodyDiv = document.createElement('div');
  bodyDiv.className = 'assistant-text';
  bodyDiv.innerHTML = escapeHtml(text || '').replace(/\n/g, '<br>');
  bubble.appendChild(bodyDiv);

  if (Array.isArray(actions) && actions.length > 0) {
    const actionsBar = document.createElement('div');
    actionsBar.style.display = 'flex';
    actionsBar.style.flexWrap = 'wrap';
    actionsBar.style.gap = '6px';
    actionsBar.style.marginTop = '8px';
    actions.forEach((act) => {
      const btn = document.createElement('button');
      btn.className = 'btn-xs';
      btn.textContent = act.label || act.command || 'Azione';
      btn.addEventListener('click', () => {
        if (act.command) sendAgentChatMessage(act.command);
      });
      actionsBar.appendChild(btn);
    });
    bubble.appendChild(actionsBar);
  }

  row.appendChild(bubble);
  stream.appendChild(row);
  if (scrollBox) {
    scrollBox.scrollTop = scrollBox.scrollHeight;
  }
}

async function sendAgentChatMessage(overrideText = null) {
  const inputEl = document.getElementById('agent-chat-input');
  const sendBtn = document.getElementById('btn-send-agent-chat');
  const selectEl = document.getElementById('agent-chat-select');

  const agentName = state.activeAgent || selectEl?.value;
  const rawText = overrideText !== null ? String(overrideText) : (inputEl?.value || '');
  const text = rawText.trim();
  if (!text) return;

  if (!agentName) {
    showToast('Seleziona prima un agente', 'error');
    return;
  }

  appendAgentChatBubble('user', text, [], 'web');
  if (overrideText === null && inputEl) {
    inputEl.value = '';
  }
  if (sendBtn) sendBtn.disabled = true;

  try {
    const res = await api.post('/api/chat', {
      agent: agentName,
      text: text,
      mode: 'agent',
    });
    const replyText = res.content || res.rendered_text || '(nessuna risposta testuale)';
    appendAgentChatBubble('assistant', replyText, res.actions || []);
  } catch (err) {
    appendAgentChatBubble('assistant', `Errore canale Web: ${err.message}`);
    showToast(`Errore chat agente: ${err.message}`, 'error');
  } finally {
    if (sendBtn) sendBtn.disabled = false;
  }
}

// ------------------------------------------------ Tab 3: Laboratorio Sandbox (Playground)
function initSandboxTab() {
  const sbSelect = document.getElementById('sb-select');
  if (sbSelect) {
    sbSelect.addEventListener('change', (e) => {
      state.activeSandbox = e.target.value;
      state.activeSession = null;
      loadSandboxData();
    });
  }

  const mdlSelect = document.getElementById('sandbox-model-select');
  if (mdlSelect) {
    mdlSelect.addEventListener('change', (e) => {
      state.activeModel = e.target.value;
    });
  }

  const btnNewSandbox = document.getElementById('btn-new-sandbox');
  if (btnNewSandbox) {
    btnNewSandbox.addEventListener('click', () => {
      const modal = document.getElementById('modal-new-sandbox');
      if (modal) modal.classList.add('open');
    });
  }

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

  const btnClearChat = document.getElementById('btn-clear-chat');
  if (btnClearChat) {
    btnClearChat.addEventListener('click', clearChatView);
  }

  const searchSessions = document.getElementById('sessions-search-input');
  if (searchSessions) {
    searchSessions.addEventListener('input', (e) => {
      filterSessionsList(e.target.value);
    });
  }

  const drawerTabs = document.querySelectorAll('.drawer-tab');
  drawerTabs.forEach((tab) => {
    tab.addEventListener('click', () => {
      const dtab = tab.dataset.dtab;
      state.activeDrawerTab = dtab;
      drawerTabs.forEach((t) => t.classList.toggle('active', t.dataset.dtab === dtab));
      document.querySelectorAll('.drawer-tab-content').forEach((p) => {
        p.classList.toggle('active', p.id === `drawer-tab-${dtab}`);
      });
      if (dtab === 'tools' && !state.toolsLoaded) loadToolsList();
      if (dtab === 'files') loadWorkspaceFiles('');
    });
  });

  const btnSaveConfig = document.getElementById('btn-save-sandbox-config');
  if (btnSaveConfig) {
    btnSaveConfig.addEventListener('click', saveSandboxConfig);
  }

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

  const btnRefreshFiles = document.getElementById('btn-refresh-files');
  if (btnRefreshFiles) {
    btnRefreshFiles.addEventListener('click', () => loadWorkspaceFiles(state.currentWorkspacePath));
  }

  const btnRunBenchmark = document.getElementById('btn-run-benchmark');
  if (btnRunBenchmark) {
    btnRunBenchmark.addEventListener('click', executeBenchmarkRun);
  }

  const btnSendChat = document.getElementById('btn-send-chat');
  if (btnSendChat) {
    btnSendChat.addEventListener('click', executeSingleTurnChat);
  }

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

function populateSandboxModelSelect() {
  const mdlSelect = document.getElementById('sandbox-model-select');
  if (!mdlSelect) return;

  const models = state.models || [];
  const currentVal = state.activeModel || state.defaultModel;
  mdlSelect.innerHTML = '';

  if (models.length === 0) {
    const opt = document.createElement('option');
    opt.value = currentVal || '';
    opt.textContent = currentVal || 'default_model';
    mdlSelect.appendChild(opt);
    return;
  }

  models.forEach((m) => {
    const opt = document.createElement('option');
    opt.value = m.key;
    opt.textContent = m.key;
    mdlSelect.appendChild(opt);
  });

  if (currentVal && models.some((m) => m.key === currentVal)) {
    mdlSelect.value = currentVal;
  } else {
    state.activeModel = models[0].key;
    mdlSelect.value = state.activeModel;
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
  const sbBadge = document.getElementById('chat-sandbox-badge');
  if (sbBadge) sbBadge.textContent = state.activeSandbox;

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

    const profileModel = res.agent_profile && res.agent_profile.model_key;
    if (profileModel) {
      state.activeModel = profileModel;
      populateSandboxModelSelect();
    }

    state.activeToolsSet = new Set(res.tools || []);
    if (state.activeDrawerTab === 'tools' && !state.toolsLoaded) {
      loadToolsList();
    } else {
      renderToolsCheckboxes();
    }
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
      model_key: state.activeModel || undefined,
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
      model: state.activeModel || state.defaultModel,
    };

    const res = await api.post(`/api/sandboxes/${state.activeSandbox}/run`, payload);
    renderFullSessionTranscription(res);
    state.activeSession = benchName;
    const titleEl = document.getElementById('chat-session-title');
    if (titleEl) titleEl.textContent = benchName;

    showToast(`Benchmark '${benchName}' completato con successo!`, 'success');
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
      model: state.activeModel || state.defaultModel,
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
    state.toolsLoaded = true;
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

// ------------------------------------------------ Modals
function initModals() {
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') {
      closeNewSandboxModal();
      closeFilePreviewModal();
    }
  });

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

  const btnCloseFilePreview = document.getElementById('btn-close-file-preview');
  if (btnCloseFilePreview) {
    btnCloseFilePreview.addEventListener('click', closeFilePreviewModal);
  }
}

function closeNewSandboxModal() {
  const modal = document.getElementById('modal-new-sandbox');
  if (modal) modal.classList.remove('open');
}

function closeFilePreviewModal() {
  const modal = document.getElementById('modal-file-preview');
  if (modal) modal.classList.remove('open');
}
