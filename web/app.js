const state = {
  sessions: [],
  session: null,
  sending: false,
  attachments: [],
  statusLoaded: false,
  statusTimer: null,
  models: [],
  modelStatuses: {},
  modelConfig: null,
};

const MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024;

const el = {
  newChatButton: document.getElementById("newChatButton"),
  sessionList: document.getElementById("sessionList"),
  chatTitle: document.getElementById("chatTitle"),
  messageList: document.getElementById("messageList"),
  modelSelect: document.getElementById("modelSelect"),
  currentModelVersion: document.getElementById("currentModelVersion"),
  modelStatusList: document.getElementById("modelStatusList"),
  refreshStatusButton: document.getElementById("refreshStatusButton"),
  modelSettingsButton: document.getElementById("modelSettingsButton"),
  modelSettingsModal: document.getElementById("modelSettingsModal"),
  closeModelSettingsButton: document.getElementById("closeModelSettingsButton"),
  settingsModelList: document.getElementById("settingsModelList"),
  settingsRefreshButton: document.getElementById("settingsRefreshButton"),
  settingsSmokeButton: document.getElementById("settingsSmokeButton"),
  settingsStatusText: document.getElementById("settingsStatusText"),
  apiModelForm: document.getElementById("apiModelForm"),
  providerInput: document.getElementById("providerInput"),
  modelIdInput: document.getElementById("modelIdInput"),
  modelLabelInput: document.getElementById("modelLabelInput"),
  runtimeModelInput: document.getElementById("runtimeModelInput"),
  apiKeyInput: document.getElementById("apiKeyInput"),
  apiKeyEnvInput: document.getElementById("apiKeyEnvInput"),
  baseUrlField: document.getElementById("baseUrlField"),
  baseUrlInput: document.getElementById("baseUrlInput"),
  modelEnabledInput: document.getElementById("modelEnabledInput"),
  resetApiModelFormButton: document.getElementById("resetApiModelFormButton"),
  fileInput: document.getElementById("fileInput"),
  attachButton: document.getElementById("attachButton"),
  attachmentTray: document.getElementById("attachmentTray"),
  messageInput: document.getElementById("messageInput"),
  sendButton: document.getElementById("sendButton"),
  stopButton: document.getElementById("stopButton"),
};

el.newChatButton.addEventListener("click", () => createSession());
el.refreshStatusButton.addEventListener("click", () => loadModelStatuses());
el.modelSettingsButton.addEventListener("click", () => openModelSettings());
el.closeModelSettingsButton.addEventListener("click", () => closeModelSettings());
el.modelSettingsModal.addEventListener("click", (event) => {
  if (event.target === el.modelSettingsModal) closeModelSettings();
});
el.settingsRefreshButton.addEventListener("click", () => refreshSettingsModels(false));
el.settingsSmokeButton.addEventListener("click", () => refreshSettingsModels(true));
el.providerInput.addEventListener("change", () => applyProviderDefaults(false));
el.apiModelForm.addEventListener("submit", (event) => {
  event.preventDefault();
  saveApiModel();
});
el.resetApiModelFormButton.addEventListener("click", () => resetApiModelForm());
el.modelSelect.addEventListener("change", () => {
  renderModelStatuses();
  updateSendState();
});
el.attachButton.addEventListener("click", () => el.fileInput.click());
el.fileInput.addEventListener("change", () => addSelectedFiles(el.fileInput.files));
el.sendButton.addEventListener("click", () => sendMessage());
el.stopButton.addEventListener("click", () => stopMessage());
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
  await loadSessions();
  if (state.sessions.length) {
    await loadSession(state.sessions[0].id);
  } else {
    await createSession();
  }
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
    updateSendState();
  } finally {
    el.refreshStatusButton.disabled = false;
  }
}

async function openModelSettings() {
  el.modelSettingsModal.hidden = false;
  await loadModelConfig();
  renderSettingsModels();
  applyProviderDefaults(true);
}

function closeModelSettings() {
  el.modelSettingsModal.hidden = true;
}

async function loadModelConfig() {
  const response = await fetch("/api/config/models");
  if (!response.ok) return;
  state.modelConfig = await response.json();
  renderSettingsModels();
}

async function refreshSettingsModels(smoke) {
  el.settingsStatusText.textContent = smoke ? "正在进行真实调用检测..." : "正在刷新检测...";
  el.settingsRefreshButton.disabled = true;
  el.settingsSmokeButton.disabled = true;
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
    el.settingsStatusText.textContent = smoke ? "真实调用检测完成" : "检测已刷新";
  } catch (error) {
    el.settingsStatusText.textContent = `检测失败：${error.message}`;
  } finally {
    el.settingsRefreshButton.disabled = false;
    el.settingsSmokeButton.disabled = false;
  }
}

async function saveApiModel() {
  const payload = {
    provider: el.providerInput.value,
    id: el.modelIdInput.value.trim(),
    label: el.modelLabelInput.value.trim(),
    model: el.runtimeModelInput.value.trim(),
    api_key: el.apiKeyInput.value.trim(),
    api_key_env: el.apiKeyEnvInput.value.trim(),
    base_url: el.baseUrlInput.value.trim(),
    enabled: el.modelEnabledInput.checked,
    capabilities: ["text"],
  };
  el.settingsStatusText.textContent = "正在保存模型配置...";
  try {
    const response = await fetch("/api/config/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || "保存失败");
    state.modelConfig = result;
    el.apiKeyInput.value = "";
    await loadModelStatuses();
    await loadModelConfig();
    el.settingsStatusText.textContent = "模型已保存，聊天模型列表已刷新";
  } catch (error) {
    el.settingsStatusText.textContent = `保存失败：${error.message}`;
  }
}

function renderSettingsModels() {
  if (!el.settingsModelList) return;
  el.settingsModelList.innerHTML = "";
  const configs = state.modelConfig && state.modelConfig.models ? state.modelConfig.models : [];
  const statuses = state.modelStatuses || {};
  configs.forEach((config) => {
    const status = statuses[config.id] || {};
    const item = document.createElement("button");
    item.type = "button";
    item.className = "settings-model-item";
    item.addEventListener("click", () => populateApiModelForm(config));
    item.disabled = config.type !== "api";

    const title = document.createElement("strong");
    title.textContent = config.label || config.id;
    const meta = document.createElement("span");
    const readiness = statusText(status);
    const runtime = status.runtime_model || config.model || "-";
    meta.textContent = `${config.type} · ${runtime} · ${readiness}`;
    const detail = document.createElement("small");
    detail.textContent = config.type === "api"
      ? `${config.provider || "api"} · ${config.has_api_key ? "Key 已保存" : "Key 未填写"}`
      : status.detail || "本地 CLI";
    item.appendChild(title);
    item.appendChild(meta);
    item.appendChild(detail);
    el.settingsModelList.appendChild(item);
  });
}

function populateApiModelForm(config) {
  if (config.type !== "api") return;
  el.providerInput.value = config.provider || "openai";
  el.modelIdInput.value = config.id || "";
  el.modelLabelInput.value = config.label || "";
  el.runtimeModelInput.value = config.model || "";
  el.apiKeyInput.value = "";
  el.apiKeyInput.placeholder = config.has_api_key ? "已保存，留空表示不修改" : "保存到 .env.local";
  el.apiKeyEnvInput.value = config.api_key_env || generatedApiKeyEnv(config.id || "");
  el.baseUrlInput.value = config.base_url || "";
  el.modelEnabledInput.checked = config.enabled !== false;
  applyProviderDefaults(true);
}

function resetApiModelForm() {
  el.apiModelForm.reset();
  el.modelEnabledInput.checked = true;
  el.apiKeyInput.placeholder = "保存到 .env.local";
  applyProviderDefaults(true);
}

function applyProviderDefaults(keepExisting) {
  const provider = el.providerInput.value;
  el.baseUrlField.hidden = provider !== "openai-compatible";
  if (keepExisting && (el.modelIdInput.value || el.runtimeModelInput.value || el.modelLabelInput.value)) {
    if (!el.apiKeyEnvInput.value && el.modelIdInput.value) {
      el.apiKeyEnvInput.value = generatedApiKeyEnv(el.modelIdInput.value);
    }
    return;
  }
  const defaults = {
    openai: { id: "openai_gpt", label: "OpenAI GPT", model: "gpt-5.5" },
    anthropic: { id: "anthropic_opus", label: "Claude Opus API", model: "claude-opus-4-8" },
    "openai-compatible": { id: "compatible_model", label: "OpenAI Compatible", model: "your-model-name" },
  }[provider];
  el.modelIdInput.value = defaults.id;
  el.modelLabelInput.value = defaults.label;
  el.runtimeModelInput.value = defaults.model;
  el.apiKeyEnvInput.value = generatedApiKeyEnv(defaults.id);
}

function generatedApiKeyEnv(modelId) {
  const normalized = String(modelId || "api_model").replace(/[^A-Za-z0-9]+/g, "_").replace(/^_+|_+$/g, "").toUpperCase();
  return `AI_DEBATE_${normalized || "API_MODEL"}_API_KEY`;
}

async function loadSessions() {
  const response = await fetch("/api/chat/sessions");
  if (!response.ok) return;
  state.sessions = await response.json();
  renderSessions();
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

  const response = await fetch(`/api/chat/session/${encodeURIComponent(state.session.id)}/message`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, model, attachments }),
  });

  if (response.ok) {
    state.session = await response.json();
    await loadSessions();
    renderChat();
  } else {
    state.attachments = pendingAttachments;
    renderAttachmentTray();
    await loadSession(state.session.id);
  }
  setSending(false);
  el.messageInput.focus();
}

async function stopMessage() {
  if (!state.session || !state.sending) return;
  el.stopButton.disabled = true;
  const response = await fetch(`/api/chat/session/${encodeURIComponent(state.session.id)}/stop`, {
    method: "POST",
  });
  if (response.ok) {
    state.session = await response.json();
    await loadSessions();
    renderChat();
  }
  setSending(false);
  el.stopButton.disabled = false;
  el.messageInput.focus();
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
}

function modelStatusTitle(status) {
  const lines = [];
  if (status.runtime_model) lines.push(`模型：${status.runtime_model}`);
  if (status.cli_version) lines.push(`CLI：${status.cli_version}`);
  if (status.api_key_env) lines.push(`API Key：${status.api_key_env}`);
  if (status.capabilities && status.capabilities.length) lines.push(`能力：${status.capabilities.join(", ")}`);
  if (status.runtime_model_source) lines.push(`来源：${status.runtime_model_source}`);
  if (!lines.length && status.detail) lines.push(status.detail);
  return lines.join("\n");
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
