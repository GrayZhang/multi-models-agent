const state = {
  view: "chat",
  sessions: [],
  session: null,
  sending: false,
  attachments: [],
  statusLoaded: false,
  statusTimer: null,
  chatPollTimer: null,
  streamAbortController: null,
  models: [],
  modelStatuses: {},
  modelConfig: null,
};

const MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024;

const el = {
  chatNavButton: document.getElementById("chatNavButton"),
  agentsNavButton: document.getElementById("agentsNavButton"),
  modelsNavButton: document.getElementById("modelsNavButton"),
  chatView: document.getElementById("chatView"),
  agentsView: document.getElementById("agentsView"),
  modelsView: document.getElementById("modelsView"),
  sidebarListTitle: document.getElementById("sidebarListTitle"),
  newChatButton: document.getElementById("newChatButton"),
  sessionList: document.getElementById("sessionList"),
  agentSidebarList: document.getElementById("agentSidebarList"),
  modelSidebarList: document.getElementById("modelSidebarList"),
  chatTitle: document.getElementById("chatTitle"),
  messageList: document.getElementById("messageList"),
  modelSelect: document.getElementById("modelSelect"),
  currentModelVersion: document.getElementById("currentModelVersion"),
  modelStatusList: document.getElementById("modelStatusList"),
  refreshStatusButton: document.getElementById("refreshStatusButton"),
  modelSettingsButton: document.getElementById("modelSettingsButton"),
  fileInput: document.getElementById("fileInput"),
  attachButton: document.getElementById("attachButton"),
  attachmentTray: document.getElementById("attachmentTray"),
  messageInput: document.getElementById("messageInput"),
  sendButton: document.getElementById("sendButton"),
  stopButton: document.getElementById("stopButton"),
  newAgentButton: document.getElementById("newAgentButton"),
  agentList: document.getElementById("agentList"),
  agentForm: document.getElementById("agentForm"),
  agentIdInput: document.getElementById("agentIdInput"),
  agentLabelInput: document.getElementById("agentLabelInput"),
  agentBaseModelInput: document.getElementById("agentBaseModelInput"),
  agentMaxStepsInput: document.getElementById("agentMaxStepsInput"),
  agentEnabledInput: document.getElementById("agentEnabledInput"),
  agentToolInputs: document.getElementById("agentToolInputs"),
  resetAgentFormButton: document.getElementById("resetAgentFormButton"),
  agentStatusText: document.getElementById("agentStatusText"),
  modelsRefreshButton: document.getElementById("modelsRefreshButton"),
  modelsSmokeButton: document.getElementById("modelsSmokeButton"),
  modelsPageList: document.getElementById("modelsPageList"),
  modelsPageStatusText: document.getElementById("modelsPageStatusText"),
  modelsPageApiForm: document.getElementById("modelsPageApiForm"),
  modelsPageProviderInput: document.getElementById("modelsPageProviderInput"),
  modelsPageModelIdInput: document.getElementById("modelsPageModelIdInput"),
  modelsPageModelLabelInput: document.getElementById("modelsPageModelLabelInput"),
  modelsPageRuntimeModelInput: document.getElementById("modelsPageRuntimeModelInput"),
  modelsPageApiKeyInput: document.getElementById("modelsPageApiKeyInput"),
  modelsPageApiKeyEnvInput: document.getElementById("modelsPageApiKeyEnvInput"),
  modelsPageBaseUrlField: document.getElementById("modelsPageBaseUrlField"),
  modelsPageBaseUrlInput: document.getElementById("modelsPageBaseUrlInput"),
  modelsPageModelEnabledInput: document.getElementById("modelsPageModelEnabledInput"),
  modelsPageCapabilityInputs: document.getElementById("modelsPageCapabilityInputs"),
  modelsPageResetApiModelFormButton: document.getElementById("modelsPageResetApiModelFormButton"),
};

el.chatNavButton.addEventListener("click", () => switchView("chat"));
el.agentsNavButton.addEventListener("click", () => switchView("agents"));
el.modelsNavButton.addEventListener("click", () => switchView("models"));
el.newChatButton.addEventListener("click", async () => {
  switchView("chat");
  await createSession();
});
el.refreshStatusButton.addEventListener("click", () => loadModelStatuses());
el.modelSettingsButton.addEventListener("click", () => switchView("models"));
el.modelSelect.addEventListener("change", () => {
  renderModelStatuses();
  updateSendState();
});
el.attachButton.addEventListener("click", () => el.fileInput.click());
el.fileInput.addEventListener("change", () => addSelectedFiles(el.fileInput.files));
el.sendButton.addEventListener("click", () => sendMessage());
el.stopButton.addEventListener("click", () => stopMessage());
el.newAgentButton.addEventListener("click", () => resetAgentForm());
el.agentForm.addEventListener("submit", (event) => {
  event.preventDefault();
  saveAgentModel();
});
el.resetAgentFormButton.addEventListener("click", () => resetAgentForm());
el.modelsRefreshButton.addEventListener("click", () => refreshModelsPage(false));
el.modelsSmokeButton.addEventListener("click", () => refreshModelsPage(true));
el.modelsPageProviderInput.addEventListener("change", () => applyModelsPageProviderDefaults(false));
el.modelsPageApiForm.addEventListener("submit", (event) => {
  event.preventDefault();
  saveModelsPageApiModel();
});
el.modelsPageResetApiModelFormButton.addEventListener("click", () => resetModelsPageApiModelForm());
el.messageInput.addEventListener("input", () => {
  autosizeComposer();
  updateSendState();
});
el.messageInput.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    sendMessage();
  }
});

init();

async function init() {
  await loadModelStatuses();
  await loadModelConfig();
  await loadSessions();
  if (state.sessions.length) {
    await loadSession(state.sessions[0].id);
  } else {
    await createSession();
  }
  switchView("chat");
  autosizeComposer();
  updateSendState();
  state.statusTimer = setInterval(loadModelStatuses, 30000);
}

async function loadModelStatuses() {
  el.refreshStatusButton.disabled = true;
  try {
    const response = await fetch("/api/models/status");
    if (!response.ok) return;
    const payload = await response.json();
    state.models = payload.models || [];
    state.modelStatuses = {};
    (payload.models || []).forEach((item) => {
      state.modelStatuses[item.id || item.model] = item;
    });
    state.statusLoaded = true;
    syncModelOptions();
    renderModelStatuses();
    renderSidebarPanels();
    renderAgentWorkspace();
    renderModelsWorkspace();
    updateSendState();
  } finally {
    el.refreshStatusButton.disabled = false;
  }
}

async function loadModelConfig() {
  const response = await fetch("/api/config/models");
  if (!response.ok) return;
  state.modelConfig = await response.json();
  renderSidebarPanels();
  renderAgentWorkspace();
  renderModelsWorkspace();
}

function capabilityOptions() {
  return state.modelConfig && state.modelConfig.capability_options
    ? state.modelConfig.capability_options
    : [
        { id: "text", label: "文本" },
        { id: "vision", label: "图片" },
        { id: "files", label: "文件" },
        { id: "file_read", label: "文件读取" },
        { id: "web_search", label: "联网搜索" },
        { id: "web_fetch", label: "网页抓取" },
        { id: "streaming", label: "流式" },
      ];
}

function renderModelsPageCapabilityInputs(selected) {
  renderCapabilityInputGroup(el.modelsPageCapabilityInputs, selected);
}

function renderCapabilityInputGroup(container, selected) {
  if (!container) return;
  const selectedSet = new Set(selected && selected.length ? selected : ["text"]);
  container.innerHTML = "";
  capabilityOptions().forEach((option) => {
    const label = document.createElement("label");
    label.className = "capability-check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = option.id;
    input.checked = selectedSet.has(option.id);
    if (option.id === "text") {
      input.checked = true;
      input.disabled = true;
    }
    const text = document.createElement("span");
    text.textContent = option.label;
    label.appendChild(input);
    label.appendChild(text);
    container.appendChild(label);
  });
}

function selectedModelsPageCapabilities() {
  return selectedCapabilityGroup(el.modelsPageCapabilityInputs);
}

function selectedCapabilityGroup(container) {
  if (!container) return ["text"];
  const selected = Array.from(container.querySelectorAll("input[type='checkbox']"))
    .filter((input) => input.checked || input.value === "text")
    .map((input) => input.value);
  return Array.from(new Set(selected.length ? selected : ["text"]));
}

function generatedApiKeyEnv(modelId) {
  const normalized = String(modelId || "api_model").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "").toUpperCase();
  return `AI_DEBATE_${normalized || "API_MODEL"}_API_KEY`;
}

function switchView(view) {
  state.view = view;
  el.chatView.hidden = view !== "chat";
  el.agentsView.hidden = view !== "agents";
  el.modelsView.hidden = view !== "models";
  [el.chatNavButton, el.agentsNavButton, el.modelsNavButton].forEach((button) => {
    button.classList.toggle("active", button.dataset.view === view);
  });
  renderSidebarPanels();
  if (view === "agents") {
    loadModelConfig();
  }
  if (view === "models") {
    loadModelConfig();
  }
}

function renderSidebarPanels() {
  if (!el.sessionList) return;
  el.sessionList.hidden = state.view !== "chat";
  el.agentSidebarList.hidden = state.view !== "agents";
  el.modelSidebarList.hidden = state.view !== "models";
  const titles = {
    chat: "对话列表",
    agents: "Agent 配置",
    models: "模型状态",
  };
  el.sidebarListTitle.textContent = titles[state.view] || "工作区";
  renderAgentSidebar();
  renderModelSidebar();
}

function agentConfigs() {
  const configs = state.modelConfig && state.modelConfig.models ? state.modelConfig.models : [];
  return configs.filter((config) => config.type === "agent");
}

function baseModelConfigs() {
  const configs = state.modelConfig && state.modelConfig.models ? state.modelConfig.models : [];
  return configs
    .filter((config) => config.type !== "agent")
    .sort((a, b) => {
      const priority = (config) => {
        if (config.id === "codex") return 0;
        if (config.id === "claude") return 1;
        if (config.type === "cli") return 2;
        return 3;
      };
      return priority(a) - priority(b) || String(a.label || a.id).localeCompare(String(b.label || b.id));
    });
}

function renderAgentSidebar() {
  if (!el.agentSidebarList) return;
  el.agentSidebarList.innerHTML = "";
  const agents = agentConfigs();
  if (!agents.length) {
    const empty = document.createElement("div");
    empty.className = "sidebar-empty";
    empty.textContent = "暂无 Agent";
    el.agentSidebarList.appendChild(empty);
    return;
  }
  agents.forEach((agent) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mini-config-item";
    button.addEventListener("click", () => {
      switchView("agents");
      populateAgentForm(agent);
    });
    const status = state.modelStatuses[agent.id] || {};
    button.innerHTML = `<strong>${escapeHtml(agent.label || agent.id)}</strong><span>${escapeHtml(agent.base_model || "-")} · ${escapeHtml(statusText(status))}</span>`;
    el.agentSidebarList.appendChild(button);
  });
}

function renderModelSidebar() {
  if (!el.modelSidebarList) return;
  el.modelSidebarList.innerHTML = "";
  state.models.forEach((model) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "mini-config-item";
    item.addEventListener("click", () => switchView("models"));
    const runtime = model.runtime_model || model.detail || "-";
    item.innerHTML = `<strong>${escapeHtml(model.label || model.id)}</strong><span>${escapeHtml(statusText(model))} · ${escapeHtml(runtime)}</span>`;
    el.modelSidebarList.appendChild(item);
  });
}

function renderAgentWorkspace() {
  if (!el.agentList) return;
  renderAgentBaseModelOptions();
  renderAgentToolInputs(currentSelectedAgentTools());
  el.agentList.innerHTML = "";
  const agents = agentConfigs();
  if (!agents.length) {
    const empty = document.createElement("div");
    empty.className = "empty-panel";
    empty.textContent = "还没有 Agent，右侧可以创建一个。";
    el.agentList.appendChild(empty);
    resetAgentForm();
    return;
  }
  agents.forEach((agent) => {
    const status = state.modelStatuses[agent.id] || {};
    const item = document.createElement("button");
    item.type = "button";
    item.className = "settings-model-item";
    item.addEventListener("click", () => populateAgentForm(agent));
    const title = document.createElement("strong");
    title.textContent = agent.label || agent.id;
    const meta = document.createElement("span");
    meta.textContent = `${agent.id} · ${statusText(status)}`;
    const detail = document.createElement("small");
    detail.textContent = `底层模型：${agent.base_model || "-"} · 工具：${(agent.tools || []).join(" / ") || "-"}`;
    item.appendChild(title);
    item.appendChild(meta);
    item.appendChild(detail);
    el.agentList.appendChild(item);
  });
  if (!el.agentIdInput.value) {
    populateAgentForm(agents[0]);
  }
}

function renderAgentBaseModelOptions(selectedValue) {
  if (!el.agentBaseModelInput) return;
  const previous = selectedValue || el.agentBaseModelInput.value;
  const bases = baseModelConfigs();
  el.agentBaseModelInput.innerHTML = "";
  bases.forEach((config) => {
    const option = document.createElement("option");
    option.value = config.id;
    const status = state.modelStatuses[config.id] || {};
    option.textContent = `${config.label || config.id}${status.ready ? " · 在线" : status.status ? ` · ${statusText(status)}` : ""}`;
    el.agentBaseModelInput.appendChild(option);
  });
  const localReady = bases.find((config) => config.type === "cli" && state.modelStatuses[config.id]?.ready);
  const anyReady = bases.find((config) => state.modelStatuses[config.id]?.ready);
  if (bases.some((config) => config.id === previous)) {
    el.agentBaseModelInput.value = previous;
  } else if (localReady) {
    el.agentBaseModelInput.value = localReady.id;
  } else if (anyReady) {
    el.agentBaseModelInput.value = anyReady.id;
  } else if (bases.length) {
    el.agentBaseModelInput.value = bases[0].id;
  }
}

function agentToolOptions() {
  return [
    { id: "app.get_state", label: "应用状态" },
    { id: "models.status", label: "模型状态" },
    { id: "project.search", label: "项目搜索" },
    { id: "project.read", label: "文件读取" },
    { id: "chat.summarize", label: "会话摘要" },
  ];
}

function renderAgentToolInputs(selected) {
  if (!el.agentToolInputs) return;
  const selectedSet = new Set(selected && selected.length ? selected : ["app.get_state", "models.status", "project.search", "chat.summarize"]);
  el.agentToolInputs.innerHTML = "";
  agentToolOptions().forEach((option) => {
    const label = document.createElement("label");
    label.className = "capability-check";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = option.id;
    input.checked = selectedSet.has(option.id);
    const text = document.createElement("span");
    text.textContent = option.label;
    label.appendChild(input);
    label.appendChild(text);
    el.agentToolInputs.appendChild(label);
  });
}

function selectedAgentTools() {
  const selected = Array.from(el.agentToolInputs.querySelectorAll("input[type='checkbox']"))
    .filter((input) => input.checked)
    .map((input) => input.value);
  return selected.length ? selected : ["app.get_state", "models.status", "project.search", "chat.summarize"];
}

function currentSelectedAgentTools() {
  if (!el.agentToolInputs || !el.agentToolInputs.children.length) return [];
  return selectedAgentTools();
}

function populateAgentForm(agent) {
  el.agentIdInput.value = agent.id || "";
  el.agentLabelInput.value = agent.label || "";
  el.agentEnabledInput.checked = agent.enabled !== false;
  el.agentMaxStepsInput.value = agent.max_steps || 6;
  renderAgentBaseModelOptions(agent.base_model);
  renderAgentToolInputs(agent.tools || []);
  el.agentStatusText.textContent = "";
}

function resetAgentForm() {
  el.agentIdInput.value = "local_dev_agent";
  el.agentLabelInput.value = "Agent · 本地开发助手";
  el.agentEnabledInput.checked = true;
  el.agentMaxStepsInput.value = 6;
  renderAgentBaseModelOptions("");
  renderAgentToolInputs(["app.get_state", "models.status", "project.search", "chat.summarize"]);
  el.agentStatusText.textContent = "";
}

async function saveAgentModel() {
  const payload = {
    id: el.agentIdInput.value.trim(),
    label: el.agentLabelInput.value.trim(),
    base_model: el.agentBaseModelInput.value,
    enabled: el.agentEnabledInput.checked,
    tools: selectedAgentTools(),
    max_steps: Number(el.agentMaxStepsInput.value || 6),
    capabilities: ["text", "files", "file_read", "streaming"],
  };
  el.agentStatusText.textContent = "正在保存 Agent...";
  try {
    const response = await fetch("/api/config/agents", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    state.modelConfig = result;
    await loadModelStatuses();
    await loadModelConfig();
    populateAgentForm((state.modelConfig.models || []).find((config) => config.id === payload.id) || payload);
    el.agentStatusText.textContent = "Agent 已保存，聊天模型列表已刷新";
  } catch (error) {
    el.agentStatusText.textContent = `保存失败：${error.message}`;
  }
}

function renderModelsWorkspace() {
  if (!el.modelsPageList) return;
  el.modelsPageList.innerHTML = "";
  const configs = state.modelConfig && state.modelConfig.models ? state.modelConfig.models : [];
  configs.forEach((config) => {
    const status = state.modelStatuses[config.id] || {};
    const item = document.createElement("button");
    item.type = "button";
    item.className = "settings-model-item";
    item.addEventListener("click", () => {
      if (config.type === "api") populateModelsPageApiModelForm(config);
      if (config.type === "agent") switchView("agents");
    });
    const title = document.createElement("strong");
    title.textContent = config.label || config.id;
    const meta = document.createElement("span");
    const runtime = status.runtime_model || config.model || config.base_model || "-";
    meta.textContent = `${config.type} · ${runtime} · ${statusText(status)}`;
    const detail = document.createElement("small");
    detail.textContent = modelConfigDetail(config, status);
    item.appendChild(title);
    item.appendChild(meta);
    item.appendChild(detail);
    el.modelsPageList.appendChild(item);
  });
  if (!el.modelsPageModelIdInput.value) {
    resetModelsPageApiModelForm();
  }
}

function modelConfigDetail(config, status) {
  if (config.type === "api") {
    return `${config.provider || "api"} · ${config.has_api_key ? "Key 已保存" : "Key 未填写"} · ${capabilityText(config.capabilities)}`;
  }
  if (config.type === "agent") {
    return `底层模型：${config.base_model || "-"} · ${status.detail || "Agent"}`;
  }
  return status.detail || "本地 CLI";
}

async function refreshModelsPage(smoke) {
  el.modelsPageStatusText.textContent = smoke ? "正在进行真实调用检测..." : "正在刷新检测...";
  el.modelsRefreshButton.disabled = true;
  el.modelsSmokeButton.disabled = true;
  try {
    const response = await fetch(`/api/models/doctor${smoke ? "?smoke=1&include_disabled=1" : "?include_disabled=1"}`);
    if (!response.ok) throw new Error("检测失败");
    const payload = await response.json();
    state.models = payload.models || [];
    state.modelStatuses = {};
    state.models.forEach((item) => {
      state.modelStatuses[item.id || item.model] = item;
    });
    renderModelStatuses();
    syncModelOptions();
    updateSendState();
    await loadModelConfig();
    el.modelsPageStatusText.textContent = smoke ? "真实调用检测完成" : "检测已刷新";
  } catch (error) {
    el.modelsPageStatusText.textContent = `检测失败：${error.message}`;
  } finally {
    el.modelsRefreshButton.disabled = false;
    el.modelsSmokeButton.disabled = false;
  }
}

function populateModelsPageApiModelForm(config) {
  el.modelsPageProviderInput.value = config.provider || "openai";
  el.modelsPageModelIdInput.value = config.id || "";
  el.modelsPageModelLabelInput.value = config.label || "";
  el.modelsPageRuntimeModelInput.value = config.model || "";
  el.modelsPageApiKeyInput.value = "";
  el.modelsPageApiKeyInput.placeholder = config.has_api_key ? "已保存，留空表示不修改" : "保存到 .env.local";
  el.modelsPageApiKeyEnvInput.value = config.api_key_env || generatedApiKeyEnv(config.id || "");
  el.modelsPageBaseUrlInput.value = config.base_url || "";
  el.modelsPageModelEnabledInput.checked = config.enabled !== false;
  renderModelsPageCapabilityInputs(config.capabilities || ["text"]);
  applyModelsPageProviderDefaults(true);
}

function resetModelsPageApiModelForm() {
  el.modelsPageApiForm.reset();
  el.modelsPageModelEnabledInput.checked = true;
  el.modelsPageApiKeyInput.placeholder = "保存到 .env.local";
  renderModelsPageCapabilityInputs(["text"]);
  applyModelsPageProviderDefaults(false);
}

function applyModelsPageProviderDefaults(keepExisting) {
  const provider = el.modelsPageProviderInput.value;
  el.modelsPageBaseUrlField.hidden = provider !== "openai-compatible";
  if (keepExisting && (el.modelsPageModelIdInput.value || el.modelsPageRuntimeModelInput.value || el.modelsPageModelLabelInput.value)) {
    if (!el.modelsPageApiKeyEnvInput.value && el.modelsPageModelIdInput.value) {
      el.modelsPageApiKeyEnvInput.value = generatedApiKeyEnv(el.modelsPageModelIdInput.value);
    }
    return;
  }
  const defaults = {
    openai: { id: "openai_gpt", label: "OpenAI GPT", model: "gpt-5.5" },
    anthropic: { id: "anthropic_opus", label: "Claude Opus API", model: "claude-opus-4-8" },
    "openai-compatible": { id: "compatible_model", label: "OpenAI Compatible", model: "your-model-name" },
  }[provider];
  el.modelsPageModelIdInput.value = defaults.id;
  el.modelsPageModelLabelInput.value = defaults.label;
  el.modelsPageRuntimeModelInput.value = defaults.model;
  el.modelsPageApiKeyEnvInput.value = generatedApiKeyEnv(defaults.id);
  renderModelsPageCapabilityInputs(["text"]);
}

async function saveModelsPageApiModel() {
  const payload = {
    provider: el.modelsPageProviderInput.value,
    id: el.modelsPageModelIdInput.value.trim(),
    label: el.modelsPageModelLabelInput.value.trim(),
    model: el.modelsPageRuntimeModelInput.value.trim(),
    api_key: el.modelsPageApiKeyInput.value.trim(),
    api_key_env: el.modelsPageApiKeyEnvInput.value.trim(),
    base_url: el.modelsPageBaseUrlInput.value.trim(),
    enabled: el.modelsPageModelEnabledInput.checked,
    capabilities: selectedModelsPageCapabilities(),
  };
  el.modelsPageStatusText.textContent = "正在保存模型配置...";
  try {
    const response = await fetch("/api/config/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    state.modelConfig = result;
    el.modelsPageApiKeyInput.value = "";
    await loadModelStatuses();
    await loadModelConfig();
    el.modelsPageStatusText.textContent = "模型已保存，聊天模型列表已刷新";
  } catch (error) {
    el.modelsPageStatusText.textContent = `保存失败：${error.message}`;
  }
}

async function loadSessions() {
  const response = await fetch("/api/chat/sessions");
  if (!response.ok) return;
  state.sessions = await response.json();
  renderSessions();
  renderSidebarPanels();
}

async function createSession() {
  const response = await fetch("/api/chat/sessions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ title: "新对话" }),
  });
  if (!response.ok) return;
  state.session = await response.json();
  await loadSessions();
  renderChat();
  el.messageInput.focus();
}

async function loadSession(id) {
  const response = await fetch(`/api/chat/session/${encodeURIComponent(id)}`);
  if (!response.ok) return;
  state.session = await response.json();
  renderChat();
  renderSessions();
  watchRunningSession();
}

async function sendMessage() {
  if (state.sending) return;
  const content = el.messageInput.value.trim();
  if (!content && !state.attachments.length) return;
  if (!state.session) {
    await createSession();
  }

  const model = el.modelSelect.value;
  const attachments = state.attachments.map(({ id, data_url, ...attachment }) => attachment);
  const optimisticAttachments = state.attachments.map(({ data, ...attachment }) => attachment);
  const pendingAttachments = state.attachments;
  const optimistic = {
    ...state.session,
    status: "running",
    messages: [
      ...(state.session.messages || []),
      {
        id: "pending-user",
        role: "user",
        content,
        attachments: optimisticAttachments,
        created_at: new Date().toISOString(),
      },
      {
        id: "pending-assistant",
        role: "assistant",
        model: modelLabel(model),
        content: "正在生成...",
        pending: true,
        created_at: new Date().toISOString(),
      },
    ],
  };

  el.messageInput.value = "";
  clearAttachments();
  autosizeComposer();
  updateSendState();
  setSending(true);
  renderMessages(optimistic);

  try {
    await sendMessageStream({ content, model, attachments });
  } catch (error) {
    if (error.name === "AbortError") return;
    const fallbackSucceeded = await sendMessagePollingFallback({ content, model, attachments });
    if (!fallbackSucceeded) {
      state.attachments = pendingAttachments;
      renderAttachmentTray();
    }
  } finally {
    state.streamAbortController = null;
    if (!state.session || state.session.status !== "running") {
      setSending(false);
    }
  }
  el.messageInput.focus();
}

async function sendMessageStream({ content, model, attachments }) {
  const controller = new AbortController();
  state.streamAbortController = controller;
  const response = await fetch(`/api/chat/session/${encodeURIComponent(state.session.id)}/message/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, model, attachments }),
    signal: controller.signal,
  });

  if (!response.ok) throw new Error("stream request failed");
  if (!response.body) {
    throw new Error("stream body unsupported");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let completed = false;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = consumeSseBuffer(buffer);
    buffer = parsed.buffer;
    parsed.events.forEach((event) => {
      handleStreamEvent(event, model);
      if (["done", "stopped", "error"].includes(event.event)) {
        completed = true;
      }
    });
  }

  buffer += decoder.decode();
  const parsed = consumeSseBuffer(buffer, true);
  parsed.events.forEach((event) => {
    handleStreamEvent(event, model);
    if (["done", "stopped", "error"].includes(event.event)) {
      completed = true;
    }
  });

  if (!completed) {
    await loadSession(state.session.id);
  }
}

async function sendMessagePollingFallback({ content, model, attachments }) {
  const response = await fetch(`/api/chat/session/${encodeURIComponent(state.session.id)}/message`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, model, attachments }),
  });

  if (response.ok) {
    state.session = await response.json();
    await loadSessions();
    renderChat();
    watchRunningSession();
    return true;
  } else {
    await loadSession(state.session.id);
    setSending(false);
    return false;
  }
}

function consumeSseBuffer(input, flush = false) {
  const normalized = input.replace(/\r\n/g, "\n");
  const events = [];
  let cursor = 0;
  while (true) {
    const boundary = normalized.indexOf("\n\n", cursor);
    if (boundary === -1) break;
    const block = normalized.slice(cursor, boundary);
    cursor = boundary + 2;
    const event = parseSseBlock(block);
    if (event) events.push(event);
  }
  const remainder = normalized.slice(cursor);
  const buffer = flush ? "" : remainder;
  if (flush && remainder.trim()) {
    const event = parseSseBlock(remainder);
    if (event) events.push(event);
  }
  return { events, buffer };
}

function parseSseBlock(block) {
  const lines = String(block || "").split("\n");
  let event = "message";
  const data = [];
  lines.forEach((line) => {
    if (line.startsWith("event:")) {
      event = line.slice(6).trim() || "message";
    } else if (line.startsWith("data:")) {
      data.push(line.slice(5).trimStart());
    }
  });
  if (!data.length) return null;
  try {
    return { event, data: JSON.parse(data.join("\n")) };
  } catch {
    return null;
  }
}

function handleStreamEvent(event, model) {
  const payload = event.data || {};
  if (event.event === "session" && payload.session) {
    state.session = payload.session;
    renderChat();
    return;
  }
  if (event.event === "delta") {
    applyStreamingAssistant(payload.content || "", model);
    return;
  }
  if (["agent_plan", "tool_call", "tool_result", "approval_required", "ui_action"].includes(event.event)) {
    applyAgentEvent(event.event, payload, model);
    return;
  }
  if (event.event === "agent_message_delta") {
    applyStreamingAssistant(payload.content || "", model);
    return;
  }
  if (["done", "stopped", "error"].includes(event.event) && payload.session) {
    state.session = payload.session;
    renderChat();
    loadSessions();
    stopSessionPolling();
  }
}

function applyAgentEvent(type, payload, model) {
  if (!state.session) return;
  const messages = state.session.messages || [];
  const event = { type, ...(payload || {}) };
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].pending) {
      const existing = Array.isArray(messages[index].agent_events) ? messages[index].agent_events : [];
      messages[index] = {
        ...messages[index],
        model: messages[index].model || modelLabel(model),
        agent_events: [...existing, event],
        pending: true,
      };
      renderMessages(state.session);
      setSending(true);
      return;
    }
  }
}

function applyStreamingAssistant(content, model) {
  if (!state.session) return;
  const messages = state.session.messages || [];
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].pending) {
      messages[index] = {
        ...messages[index],
        model: messages[index].model || modelLabel(model),
        content: content || "正在生成...",
        pending: true,
      };
      renderMessages(state.session);
      setSending(true);
      return;
    }
  }
}

async function stopMessage() {
  if (!state.session || !state.sending) return;
  el.stopButton.disabled = true;
  stopSessionPolling();
  const response = await fetch(`/api/chat/session/${encodeURIComponent(state.session.id)}/stop`, {
    method: "POST",
  });
  if (state.streamAbortController) {
    state.streamAbortController.abort();
    state.streamAbortController = null;
  }
  if (response.ok) {
    state.session = await response.json();
    await loadSessions();
    renderChat();
  }
  setSending(false);
  el.stopButton.disabled = false;
  el.messageInput.focus();
}

function watchRunningSession() {
  stopSessionPolling();
  if (!state.session || state.session.status !== "running") return;
  const sessionId = state.session.id;
  state.chatPollTimer = setInterval(async () => {
    if (!state.session || state.session.id !== sessionId) {
      stopSessionPolling();
      return;
    }
    const response = await fetch(`/api/chat/session/${encodeURIComponent(sessionId)}`);
    if (!response.ok) return;
    state.session = await response.json();
    renderChat();
    if (state.session.status !== "running") {
      stopSessionPolling();
      await loadSessions();
    }
  }, 1000);
}

function stopSessionPolling() {
  if (!state.chatPollTimer) return;
  clearInterval(state.chatPollTimer);
  state.chatPollTimer = null;
}

function renderSessions() {
  el.sessionList.innerHTML = "";
  state.sessions.forEach((session) => {
    const button = document.createElement("button");
    button.className = "session-item";
    button.classList.toggle("active", state.session && session.id === state.session.id);
    button.addEventListener("click", () => loadSession(session.id));

    const title = document.createElement("span");
    title.className = "session-title";
    title.textContent = session.title || "新对话";

    const meta = document.createElement("span");
    meta.className = "session-meta";
    meta.textContent = `${session.message_count || 0} 条 · ${formatDate(session.updated_at)}`;

    button.appendChild(title);
    button.appendChild(meta);
    el.sessionList.appendChild(button);
  });
}

function renderChat() {
  const session = state.session;
  el.chatTitle.textContent = session ? session.title || "新对话" : "新对话";
  setSending(Boolean(session && session.status === "running"));
  renderMessages(session || { messages: [] });
  renderModelStatuses();
}

function renderModelStatuses() {
  el.modelStatusList.innerHTML = "";
  state.models.forEach((status) => {
    const model = status.id || status.model;
    const button = document.createElement("button");
    button.type = "button";
    button.className = "model-status";
    button.classList.toggle("online", Boolean(status.ready || status.online));
    button.classList.toggle("offline", state.statusLoaded && !(status.ready || status.online));
    button.classList.toggle("active", el.modelSelect.value === model);
    button.title = modelStatusTitle(status);
    button.addEventListener("click", () => {
      el.modelSelect.value = model;
      renderModelStatuses();
      updateSendState();
    });

    const dot = document.createElement("span");
    dot.className = "status-dot";

    const label = document.createElement("span");
    label.textContent = `${modelLabel(model)} ${statusText(status)}`;

    button.appendChild(dot);
    button.appendChild(label);
    if (status.capabilities && status.capabilities.length) {
      const caps = document.createElement("small");
      caps.textContent = capabilityText(status.capabilities);
      button.appendChild(caps);
    }
    el.modelStatusList.appendChild(button);
  });
  renderCurrentModelVersion();
}

function syncModelOptions() {
  const previous = el.modelSelect.value;
  el.modelSelect.innerHTML = "";
  state.models.forEach((status) => {
    const id = status.id || status.model;
    const option = document.createElement("option");
    option.value = id;
    option.textContent = status.label || id;
    option.disabled = !(status.ready || status.online);
    el.modelSelect.appendChild(option);
  });

  const ids = state.models.map((status) => status.id || status.model);
  const ready = state.models.find((status) => status.ready || status.online);
  if (ids.includes(previous)) {
    el.modelSelect.value = previous;
  } else if (ready) {
    el.modelSelect.value = ready.id || ready.model;
  } else if (ids.length) {
    el.modelSelect.value = ids[0];
  }
}

function renderCurrentModelVersion() {
  const status = state.modelStatuses[el.modelSelect.value];
  if (!state.statusLoaded || !status) {
    el.currentModelVersion.textContent = "模型检测中";
    return;
  }
  if (!status.online) {
    el.currentModelVersion.textContent = `状态：${status.detail || "离线"}`;
    return;
  }
  const runtimeModel = status.runtime_model || "CLI 默认模型";
  el.currentModelVersion.textContent = `当前模型：${runtimeModel}`;
  el.currentModelVersion.title = `能力：${capabilityText(status.capabilities)}`;
}

function modelStatusTitle(status) {
  const lines = [];
  if (status.runtime_model) lines.push(`模型：${status.runtime_model}`);
  if (status.cli_version) lines.push(`CLI：${status.cli_version}`);
  if (status.api_key_env) lines.push(`API Key：${status.api_key_env}`);
  if (status.capabilities && status.capabilities.length) lines.push(`能力：${capabilityText(status.capabilities)}`);
  if (status.runtime_model_source) lines.push(`来源：${status.runtime_model_source}`);
  if (!lines.length && status.detail) lines.push(status.detail);
  return lines.join("\n");
}

function capabilityText(capabilities) {
  const labels = {
    text: "文本",
    vision: "图片",
    files: "文件",
    file_read: "读文件",
    web_search: "搜索",
    web_fetch: "抓网页",
    streaming: "流式",
  };
  const list = Array.from(new Set(capabilities || []))
    .map((item) => labels[item] || item)
    .filter(Boolean);
  return list.length ? list.join(" / ") : "未声明";
}

function renderMessages(session) {
  const messages = session.messages || [];
  el.messageList.innerHTML = "";

  if (!messages.length) {
    const empty = document.createElement("div");
    empty.className = "empty-state";
    empty.textContent = "暂无消息";
    el.messageList.appendChild(empty);
    return;
  }

  messages.forEach((message) => {
    const item = document.createElement("article");
    item.className = `message ${message.role || "assistant"}`;
    if (message.pending) item.classList.add("pending");

    const header = document.createElement("div");
    header.className = "message-header";
    header.textContent = messageLabel(message);

    const body = document.createElement("div");
    body.className = "message-body markdown";
    body.innerHTML = renderMarkdown(message.content || "");
    if (message.reasoning_summary) {
      body.insertBefore(renderReasoningSummary(message.reasoning_summary), body.firstChild);
    }
    if (message.agent_events && message.agent_events.length) {
      body.insertBefore(renderAgentEvents(message.agent_events), body.firstChild);
    }
    if (message.attachments && message.attachments.length) {
      body.appendChild(renderMessageAttachments(message.attachments));
    }

    item.appendChild(header);
    item.appendChild(body);
    el.messageList.appendChild(item);
  });

  requestAnimationFrame(() => {
    el.messageList.scrollTop = el.messageList.scrollHeight;
  });
}

function renderReasoningSummary(summary) {
  const details = document.createElement("details");
  details.className = "reasoning-summary";
  const title = document.createElement("summary");
  title.textContent = "思路摘要";
  const content = document.createElement("div");
  content.className = "reasoning-summary-body markdown";
  content.innerHTML = renderMarkdown(summary || "");
  details.appendChild(title);
  details.appendChild(content);
  return details;
}

function renderAgentEvents(events) {
  const wrapper = document.createElement("div");
  wrapper.className = "agent-events";
  const title = document.createElement("div");
  title.className = "agent-events-title";
  title.textContent = "Agent 执行过程";
  wrapper.appendChild(title);

  events.forEach((event) => {
    const item = document.createElement("div");
    item.className = `agent-event ${event.type || "event"}`;

    const heading = document.createElement("div");
    heading.className = "agent-event-heading";
    heading.textContent = agentEventTitle(event);
    item.appendChild(heading);

    const body = document.createElement("div");
    body.className = "agent-event-body";
    if (event.type === "agent_plan" && Array.isArray(event.items)) {
      const list = document.createElement("ol");
      event.items.forEach((text) => {
        const li = document.createElement("li");
        li.textContent = text;
        list.appendChild(li);
      });
      body.appendChild(list);
    } else if (event.type === "tool_call") {
      body.textContent = agentToolArgsText(event.args);
    } else if (event.preview) {
      const summary = document.createElement("p");
      summary.textContent = event.summary || "";
      const preview = document.createElement("pre");
      preview.textContent = event.preview;
      body.appendChild(summary);
      body.appendChild(preview);
    } else {
      body.textContent = event.summary || event.reason || "";
    }
    item.appendChild(body);
    wrapper.appendChild(item);
  });
  return wrapper;
}

function agentEventTitle(event) {
  if (event.type === "agent_plan") return "计划";
  if (event.type === "tool_call") return `调用工具：${event.tool || "-"}`;
  if (event.type === "tool_result") return `工具结果：${event.tool || "-"}`;
  if (event.type === "approval_required") return `等待确认：${event.tool || "-"}`;
  if (event.type === "ui_action") return `建议操作：${event.label || event.action || "-"}`;
  return event.type || "事件";
}

function agentToolArgsText(args) {
  const keys = Object.keys(args || {});
  if (!keys.length) return "无参数";
  return keys.map((key) => `${key}: ${String(args[key])}`).join("，");
}

function messageLabel(message) {
  if (message.role === "user") return "你";
  if (message.role === "error") return "错误";
  if (message.role === "status") return "状态";
  return message.model || "assistant";
}

function setSending(isSending) {
  state.sending = isSending;
  el.modelSelect.disabled = isSending;
  el.newChatButton.disabled = isSending;
  el.attachButton.disabled = isSending;
  el.sendButton.hidden = isSending;
  el.stopButton.hidden = !isSending;
  el.stopButton.disabled = !isSending;
  updateSendState();
}

function updateSendState() {
  el.sendButton.disabled = state.sending || (!el.messageInput.value.trim() && !state.attachments.length) || !selectedModelOnline();
}

function selectedModelOnline() {
  if (!state.statusLoaded) return false;
  const status = state.modelStatuses[el.modelSelect.value];
  return Boolean(status && (status.ready || status.online));
}

function modelLabel(model) {
  const status = state.modelStatuses[model];
  if (status && status.label) return status.label;
  if (model === "codex") return "Codex";
  if (model === "claude") return "Claude Code";
  return model;
}

function statusText(status) {
  if (!state.statusLoaded || status.status === "checking") return "检测中";
  if (status.ready || status.online) return "在线";
  if (status.status === "unconfigured") return "未配置";
  if (status.status === "disabled") return "已禁用";
  return "离线";
}

async function addSelectedFiles(fileList) {
  const files = Array.from(fileList || []);
  el.fileInput.value = "";
  if (!files.length) return;
  const remainingSlots = Math.max(0, 8 - state.attachments.length);
  const selected = files
    .filter((file) => file.size <= MAX_ATTACHMENT_BYTES)
    .slice(0, remainingSlots);
  const loaded = await Promise.all(selected.map(readFileAttachment));
  state.attachments.push(...loaded);
  renderAttachmentTray();
  updateSendState();
}

function readFileAttachment(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      resolve({
        id: `a-${Date.now()}-${Math.random().toString(16).slice(2)}`,
        name: file.name,
        type: file.type || "application/octet-stream",
        size: file.size,
        data: dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl,
        data_url: dataUrl,
      });
    };
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
}

function clearAttachments() {
  state.attachments = [];
  renderAttachmentTray();
}

function removeAttachment(id) {
  state.attachments = state.attachments.filter((attachment) => attachment.id !== id);
  renderAttachmentTray();
  updateSendState();
}

function renderAttachmentTray() {
  el.attachmentTray.innerHTML = "";
  el.attachmentTray.hidden = state.attachments.length === 0;
  state.attachments.forEach((attachment) => {
    const item = document.createElement("div");
    item.className = "attachment-chip";

    const preview = document.createElement("div");
    preview.className = "attachment-preview";
    if (attachment.type.startsWith("image/") && attachment.data_url) {
      const img = document.createElement("img");
      img.src = attachment.data_url;
      img.alt = attachment.name;
      preview.appendChild(img);
    } else {
      preview.textContent = fileInitial(attachment.name);
    }

    const meta = document.createElement("div");
    meta.className = "attachment-meta";
    const name = document.createElement("strong");
    name.textContent = attachment.name;
    const size = document.createElement("span");
    size.textContent = formatBytes(attachment.size);
    meta.appendChild(name);
    meta.appendChild(size);

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "attachment-remove";
    remove.textContent = "移除";
    remove.addEventListener("click", () => removeAttachment(attachment.id));

    item.appendChild(preview);
    item.appendChild(meta);
    item.appendChild(remove);
    el.attachmentTray.appendChild(item);
  });
}

function renderMessageAttachments(attachments) {
  const list = document.createElement("div");
  list.className = "message-attachments";
  attachments.forEach((attachment) => {
    const item = document.createElement("a");
    item.className = "message-attachment";
    item.href = attachment.url || attachment.data_url || "#";
    item.target = "_blank";
    item.rel = "noreferrer";

    const preview = document.createElement("span");
    preview.className = "message-attachment-preview";
    if (attachment.type && attachment.type.startsWith("image/") && (attachment.url || attachment.data_url)) {
      const img = document.createElement("img");
      img.src = attachment.url || attachment.data_url;
      img.alt = attachment.name || "image";
      preview.appendChild(img);
    } else {
      preview.textContent = fileInitial(attachment.name || "file");
    }

    const meta = document.createElement("span");
    meta.className = "message-attachment-meta";
    const name = document.createElement("strong");
    name.textContent = attachment.name || "附件";
    const size = document.createElement("span");
    size.textContent = formatBytes(attachment.size || 0);
    meta.appendChild(name);
    meta.appendChild(size);

    item.appendChild(preview);
    item.appendChild(meta);
    list.appendChild(item);
  });
  return list;
}

function fileInitial(name) {
  return (name || "F").trim().charAt(0).toUpperCase();
}

function formatBytes(value) {
  const size = Number(value || 0);
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function autosizeComposer() {
  el.messageInput.style.height = "auto";
  const nextHeight = Math.min(el.messageInput.scrollHeight, 180);
  el.messageInput.style.height = `${Math.max(nextHeight, 44)}px`;
}

function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function renderMarkdown(markdown) {
  const lines = String(markdown || "").split("\n");
  let html = "";
  let inCode = false;
  let tableRows = [];

  const flushTable = () => {
    if (!tableRows.length) return;
    html += "<table>";
    tableRows.forEach((row, index) => {
      if (index === 1 && row.every((cell) => /^:?-{3,}:?$/.test(cell.trim()))) return;
      const tag = index === 0 ? "th" : "td";
      html += "<tr>" + row.map((cell) => `<${tag}>${inline(cell.trim())}</${tag}>`).join("") + "</tr>";
    });
    html += "</table>";
    tableRows = [];
  };

  lines.forEach((line) => {
    if (line.startsWith("```")) {
      flushTable();
      html += inCode ? "</code></pre>" : "<pre><code>";
      inCode = !inCode;
      return;
    }
    if (inCode) {
      html += `${escapeHtml(line)}\n`;
      return;
    }
    if (/^\|.+\|$/.test(line.trim())) {
      tableRows.push(line.trim().slice(1, -1).split("|"));
      return;
    }
    flushTable();
    if (!line.trim()) {
      return;
    }
    if (line.startsWith("# ")) {
      html += `<h1>${inline(line.slice(2))}</h1>`;
    } else if (line.startsWith("## ")) {
      html += `<h2>${inline(line.slice(3))}</h2>`;
    } else if (line.startsWith("### ")) {
      html += `<h3>${inline(line.slice(4))}</h3>`;
    } else if (/^\d+\.\s+/.test(line) || /^[-*]\s+/.test(line)) {
      html += `<p>${inline(line)}</p>`;
    } else {
      html += `<p>${inline(line)}</p>`;
    }
  });
  flushTable();
  if (inCode) html += "</code></pre>";
  return html;
}

function inline(value) {
  return escapeHtml(value)
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/`([^`]+)`/g, "<code>$1</code>");
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
