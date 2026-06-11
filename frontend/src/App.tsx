import {
  Activity,
  Bot,
  Boxes,
  BrainCircuit,
  Check,
  ChevronRight,
  Circle,
  FileText,
  Image as ImageIcon,
  Loader2,
  Menu,
  MessageSquare,
  Paperclip,
  Plus,
  RefreshCcw,
  Search,
  Send,
  Settings2,
  ShieldCheck,
  Sparkles,
  Square,
  Terminal,
  Trash2,
  Wrench,
  X,
} from "lucide-react";
import { FormEvent, useEffect, useMemo, useRef, useState } from "react";
import {
  createSession,
  fetchModelConfig,
  fetchModelStatuses,
  fetchSession,
  fetchSessions,
  saveAgentModel,
  saveApiModel,
  sendMessageStream,
  stopSession,
} from "./api";
import type {
  AgentEvent,
  AgentForm,
  ApiModelForm,
  ChatMessage,
  ChatSession,
  DraftAttachment,
  ModelConfig,
  ModelConfigPayload,
  ModelStatus,
  ModelStatusPayload,
  WorkspaceView,
} from "./types";
import {
  capabilityText,
  cn,
  escapeHtml,
  fileInitial,
  formatBytes,
  formatDate,
  generatedApiKeyEnv,
  modelId,
  statusLabel,
  truncateMiddle,
} from "./lib/utils";

const MAX_ATTACHMENT_BYTES = 12 * 1024 * 1024;
const TOOL_OPTIONS = ["read_file", "list_files", "grep", "web_fetch", "web_search", "shell"];

const DEFAULT_API_FORM: ApiModelForm = {
  provider: "openai",
  id: "",
  label: "",
  model: "",
  api_key: "",
  api_key_env: "",
  base_url: "",
  enabled: true,
  capabilities: ["text", "streaming"],
};

const DEFAULT_AGENT_FORM: AgentForm = {
  id: "",
  label: "",
  base_model: "",
  max_steps: 6,
  enabled: true,
  tools: ["read_file", "list_files", "grep"],
  capabilities: ["text", "files", "file_read", "streaming"],
};

function App() {
  const [view, setView] = useState<WorkspaceView>("chat");
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [session, setSession] = useState<ChatSession | null>(null);
  const [statuses, setStatuses] = useState<ModelStatusPayload | null>(null);
  const [config, setConfig] = useState<ModelConfigPayload | null>(null);
  const [selectedModel, setSelectedModel] = useState("");
  const [input, setInput] = useState("");
  const [attachments, setAttachments] = useState<DraftAttachment[]>([]);
  const [loading, setLoading] = useState(true);
  const [sending, setSending] = useState(false);
  const [stopping, setStopping] = useState(false);
  const [notice, setNotice] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [statusOpen, setStatusOpen] = useState(false);
  const [apiForm, setApiForm] = useState<ApiModelForm>(DEFAULT_API_FORM);
  const [agentForm, setAgentForm] = useState<AgentForm>(DEFAULT_AGENT_FORM);
  const [savingModel, setSavingModel] = useState(false);
  const [savingAgent, setSavingAgent] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const messageEndRef = useRef<HTMLDivElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  const statusById = useMemo(() => {
    const map = new Map<string, ModelStatus>();
    statuses?.models.forEach((status) => map.set(modelId(status), status));
    return map;
  }, [statuses]);

  const modelList = useMemo(() => {
    const fromStatus = statuses?.models || [];
    const configOnly =
      config?.models.filter((item) => !fromStatus.some((status) => modelId(status) === item.id)) || [];
    return [...fromStatus, ...configOnly.map(configToStatus)];
  }, [config?.models, statuses?.models]);

  const readyModels = useMemo(() => modelList.filter((item) => item.ready && item.enabled), [modelList]);
  const selectedStatus = statusById.get(selectedModel) || modelList.find((item) => modelId(item) === selectedModel);
  const currentMessages = session?.messages || [];
  const isSessionRunning = Boolean(session?.status === "running" || sending);

  useEffect(() => {
    void hydrate();
    const timer = window.setInterval(() => void refreshStatuses(), 30_000);
    return () => window.clearInterval(timer);
  }, []);

  useEffect(() => {
    messageEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [currentMessages.length, currentMessages[currentMessages.length - 1]?.content]);

  async function hydrate() {
    setLoading(true);
    try {
      const [statusPayload, configPayload, sessionList] = await Promise.all([
        fetchModelStatuses(true),
        fetchModelConfig(),
        fetchSessions(),
      ]);
      setStatuses(statusPayload);
      setConfig(configPayload);
      const chosenModel = chooseInitialModel(statusPayload.models, configPayload.models);
      if (chosenModel) setSelectedModel(chosenModel);

      let list = sessionList;
      let active = list[0];
      if (!active) {
        active = await createSession("新对话");
        list = [active];
      }
      setSessions(list);
      await selectSession(active.id);
      primeForms(configPayload, statusPayload.models);
      setNotice("");
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setLoading(false);
    }
  }

  async function refreshStatuses() {
    try {
      const payload = await fetchModelStatuses(true);
      setStatuses(payload);
      setNotice("");
    } catch (error) {
      setNotice(errorMessage(error));
    }
  }

  async function refreshConfig() {
    const payload = await fetchModelConfig();
    setConfig(payload);
    return payload;
  }

  async function selectSession(id: string) {
    const next = await fetchSession(id);
    mergeSession(next);
    setSidebarOpen(false);
  }

  async function handleNewSession() {
    const next = await createSession("新对话");
    setSessions((items) => [next, ...items.filter((item) => item.id !== next.id)]);
    setSession(next);
    setInput("");
    setAttachments([]);
    setView("chat");
  }

  function mergeSession(next: ChatSession) {
    setSession(next);
    setSessions((items) => {
      const rest = items.filter((item) => item.id !== next.id);
      const summary = {
        ...next,
        messages: undefined,
        message_count: next.messages?.length ?? next.message_count,
      };
      return [summary, ...rest].sort((a, b) => Date.parse(b.updated_at) - Date.parse(a.updated_at));
    });
  }

  async function handleSubmit(event?: FormEvent) {
    event?.preventDefault();
    const content = input.trim();
    if ((!content && !attachments.length) || sending || !selectedModel) return;
    let active = session;
    if (!active) {
      active = await createSession("新对话");
      mergeSession(active);
    }

    const upload = attachments;
    setInput("");
    setAttachments([]);
    setSending(true);
    setNotice("");
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      let completed = false;
      await sendMessageStream({
        sessionId: active.id,
        content,
        model: selectedModel,
        attachments: upload,
        signal: controller.signal,
        onEvent: (streamEvent) => {
          if (streamEvent.event === "session" && streamEvent.data.session) {
            mergeSession(streamEvent.data.session as ChatSession);
            return;
          }
          if (streamEvent.event === "delta") {
            applyStreamDelta(String(streamEvent.data.content || ""));
            return;
          }
          if (["done", "error", "stopped"].includes(streamEvent.event)) {
            completed = true;
            if (streamEvent.data.session) mergeSession(streamEvent.data.session as ChatSession);
            return;
          }
          applyAgentEvent({ type: streamEvent.event, ...(streamEvent.data || {}) } as AgentEvent);
        },
      });
      if (!completed) {
        const next = await fetchSession(active.id);
        mergeSession(next);
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") {
        return;
      }
      setNotice(errorMessage(error));
      const next = await fetchSession(active.id).catch(() => null);
      if (next) mergeSession(next);
    } finally {
      abortRef.current = null;
      setSending(false);
    }
  }

  async function handleStop() {
    if (!session || stopping) return;
    setStopping(true);
    abortRef.current?.abort();
    try {
      const next = await stopSession(session.id);
      mergeSession(next);
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setStopping(false);
      setSending(false);
    }
  }

  function applyStreamDelta(content: string) {
    setSession((prev) => {
      if (!prev) return prev;
      const messages = [...(prev.messages || [])];
      const index = findPendingAssistantIndex(messages);
      if (index >= 0) {
        messages[index] = { ...messages[index], content, pending: true };
      } else {
        messages.push(newLocalAssistantMessage(content));
      }
      return { ...prev, status: "running", messages };
    });
  }

  function applyAgentEvent(event: AgentEvent) {
    setSession((prev) => {
      if (!prev) return prev;
      const messages = [...(prev.messages || [])];
      const index = findPendingAssistantIndex(messages);
      if (index >= 0) {
        const existing = messages[index].agent_events || [];
        messages[index] = { ...messages[index], agent_events: [...existing, event], pending: true };
      }
      return { ...prev, messages };
    });
  }

  async function handleFiles(files: FileList | null) {
    const list = Array.from(files || []);
    if (fileInputRef.current) fileInputRef.current.value = "";
    if (!list.length) return;
    const remaining = Math.max(0, 8 - attachments.length);
    const selected = list.filter((file) => file.size <= MAX_ATTACHMENT_BYTES).slice(0, remaining);
    const loaded = await Promise.all(selected.map(readDraftAttachment));
    setAttachments((items) => [...items, ...loaded]);
    if (selected.length !== list.length) {
      setNotice("部分文件超过大小限制或数量上限，已自动跳过。");
    }
  }

  function removeAttachment(id: string) {
    setAttachments((items) => items.filter((item) => item.id !== id));
  }

  function toggleApiCapability(id: string) {
    setApiForm((form) => ({ ...form, capabilities: toggleValue(form.capabilities, id) }));
  }

  function toggleAgentCapability(id: string) {
    setAgentForm((form) => ({ ...form, capabilities: toggleValue(form.capabilities, id) }));
  }

  function toggleAgentTool(id: string) {
    setAgentForm((form) => ({ ...form, tools: toggleValue(form.tools, id) }));
  }

  async function handleSaveApiModel(event: FormEvent) {
    event.preventDefault();
    setSavingModel(true);
    try {
      const payload = {
        ...apiForm,
        api_key_env: apiForm.api_key_env || generatedApiKeyEnv(apiForm.id),
        label: apiForm.label || apiForm.id,
      };
      const next = await saveApiModel(payload);
      setConfig(next);
      const refreshed = await fetchModelStatuses(true);
      setStatuses(refreshed);
      setSelectedModel(payload.id);
      setApiForm({ ...DEFAULT_API_FORM, provider: payload.provider });
      setNotice("模型配置已保存。");
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setSavingModel(false);
    }
  }

  async function handleSaveAgent(event: FormEvent) {
    event.preventDefault();
    setSavingAgent(true);
    try {
      const payload = {
        ...agentForm,
        label: agentForm.label || agentForm.id,
        base_model: agentForm.base_model || readyModels[0]?.id || modelList[0]?.id || "",
      };
      const next = await saveAgentModel(payload);
      setConfig(next);
      const refreshed = await fetchModelStatuses(true);
      setStatuses(refreshed);
      setSelectedModel(payload.id);
      setAgentForm({
        ...DEFAULT_AGENT_FORM,
        base_model: payload.base_model,
      });
      setNotice("Agent 配置已保存。");
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setSavingAgent(false);
    }
  }

  function selectConfiguredModel(model: ModelConfig) {
    if (model.type === "api") {
      setApiForm({
        provider: model.provider || "openai",
        id: model.id,
        label: model.label || model.id,
        model: model.model || "",
        api_key: "",
        api_key_env: model.api_key_env || generatedApiKeyEnv(model.id),
        base_url: model.base_url || "",
        enabled: model.enabled,
        capabilities: model.capabilities || ["text"],
      });
      setView("models");
    } else if (model.type === "agent") {
      setAgentForm({
        id: model.id,
        label: model.label || model.id,
        base_model: model.base_model || "",
        max_steps: model.max_steps || 6,
        enabled: model.enabled,
        tools: model.tools || [],
        capabilities: model.capabilities || ["text", "files", "file_read", "streaming"],
      });
      setView("agents");
    }
  }

  return (
    <div className="app-shell">
      <Sidebar
        view={view}
        sessions={sessions}
        activeSessionId={session?.id}
        open={sidebarOpen}
        onClose={() => setSidebarOpen(false)}
        onViewChange={setView}
        onNewSession={handleNewSession}
        onSelectSession={(id) => void selectSession(id)}
      />

      <main className="main-shell">
        <TopBar
          view={view}
          session={session}
          selectedModel={selectedModel}
          selectedStatus={selectedStatus}
          models={modelList}
          readyCount={readyModels.length}
          loading={loading}
          onMenu={() => setSidebarOpen(true)}
          onViewChange={setView}
          onModelChange={setSelectedModel}
          onStatusToggle={() => setStatusOpen((open) => !open)}
          onSettings={() => setView("models")}
          onRefresh={() => void hydrate()}
        />

        {notice ? (
          <div className="notice" role="status">
            <span>{notice}</span>
            <button type="button" onClick={() => setNotice("")} aria-label="关闭提示">
              <X size={16} />
            </button>
          </div>
        ) : null}

        {view === "chat" ? (
          <section className="workspace-grid">
            <div className="conversation-panel">
              <MessageList messages={currentMessages} loading={loading} />
              <div ref={messageEndRef} />
              <Composer
                value={input}
                attachments={attachments}
                sending={isSessionRunning}
                selectedReady={Boolean(selectedStatus?.ready)}
                fileInputRef={fileInputRef}
                onChange={setInput}
                onSubmit={handleSubmit}
                onStop={handleStop}
                onFiles={(files) => void handleFiles(files)}
                onRemoveAttachment={removeAttachment}
                stopping={stopping}
              />
            </div>
            <StatusDrawer
              open={statusOpen}
              session={session}
              selectedStatus={selectedStatus}
              statuses={modelList}
              onClose={() => setStatusOpen(false)}
              onRefresh={() => void refreshStatuses()}
              onViewChange={setView}
            />
          </section>
        ) : null}

        {view === "models" ? (
          <ModelsView
            config={config}
            statuses={modelList}
            apiForm={apiForm}
            saving={savingModel}
            onRefresh={() => void Promise.all([refreshStatuses(), refreshConfig()])}
            onFormChange={setApiForm}
            onToggleCapability={toggleApiCapability}
            onSubmit={handleSaveApiModel}
            onSelectConfiguredModel={selectConfiguredModel}
          />
        ) : null}

        {view === "agents" ? (
          <AgentsView
            config={config}
            statuses={modelList}
            agentForm={agentForm}
            saving={savingAgent}
            onFormChange={setAgentForm}
            onToggleCapability={toggleAgentCapability}
            onToggleTool={toggleAgentTool}
            onSubmit={handleSaveAgent}
            onSelectConfiguredModel={selectConfiguredModel}
          />
        ) : null}
      </main>
    </div>
  );
}

function Sidebar(props: {
  view: WorkspaceView;
  sessions: ChatSession[];
  activeSessionId?: string;
  open: boolean;
  onClose: () => void;
  onViewChange: (view: WorkspaceView) => void;
  onNewSession: () => void;
  onSelectSession: (id: string) => void;
}) {
  const navItems: Array<{ id: WorkspaceView; label: string; icon: typeof MessageSquare }> = [
    { id: "chat", label: "对话", icon: MessageSquare },
    { id: "agents", label: "Agent", icon: Bot },
    { id: "models", label: "模型", icon: Settings2 },
  ];
  return (
    <>
      <aside className={cn("sidebar", props.open && "sidebar-open")}>
        <div className="brand-block">
          <div className="brand-mark">
            <Boxes size={22} />
          </div>
          <div>
            <strong className="notranslate" translate="no">Model Desk</strong>
            <span>本地多模型工作台</span>
          </div>
          <button className="icon-button mobile-only" type="button" onClick={props.onClose} aria-label="关闭侧栏">
            <X size={18} />
          </button>
        </div>

        <nav className="workspace-nav">
          {navItems.map((item) => {
            const Icon = item.icon;
            return (
              <button
                key={item.id}
                className={cn("nav-item", props.view === item.id && "active")}
                type="button"
                onClick={() => props.onViewChange(item.id)}
              >
                <Icon size={18} />
                <span className={item.id === "agents" ? "notranslate" : undefined} translate={item.id === "agents" ? "no" : undefined}>
                  {item.label}
                </span>
              </button>
            );
          })}
        </nav>

        <button className="new-chat-button" type="button" onClick={props.onNewSession}>
          <Plus size={18} />
          新对话
        </button>

        <div className="sidebar-section-title">最近对话</div>
        <div className="session-list">
          {props.sessions.map((item) => (
            <button
              key={item.id}
              className={cn("session-item", item.id === props.activeSessionId && "active")}
              type="button"
              onClick={() => props.onSelectSession(item.id)}
            >
              <span>{item.title || "新对话"}</span>
              <small>
                {item.message_count || item.messages?.length || 0} 条 · {formatDate(item.updated_at)}
              </small>
            </button>
          ))}
          {!props.sessions.length ? <p className="empty-sidebar">还没有对话</p> : null}
        </div>
      </aside>
      {props.open ? <button className="sidebar-backdrop" type="button" onClick={props.onClose} aria-label="关闭侧栏" /> : null}
    </>
  );
}

function TopBar(props: {
  view: WorkspaceView;
  session: ChatSession | null;
  selectedModel: string;
  selectedStatus?: ModelStatus;
  models: ModelStatus[];
  readyCount: number;
  loading: boolean;
  onMenu: () => void;
  onViewChange: (view: WorkspaceView) => void;
  onModelChange: (model: string) => void;
  onStatusToggle: () => void;
  onSettings: () => void;
  onRefresh: () => void;
}) {
  return (
    <header className="topbar">
      <div className="topbar-title">
        <button className="icon-button desktop-hidden" type="button" onClick={props.onMenu} aria-label="打开侧栏">
          <Menu size={20} />
        </button>
        <div>
          <span className="eyebrow">
            {props.view === "chat" ? "当前对话" : props.view === "agents" ? "Agent 配置" : "模型设置"}
          </span>
          <h1>{props.view === "chat" ? props.session?.title || "新对话" : props.view === "agents" ? "Agent 工作流" : "模型与供应商"}</h1>
        </div>
      </div>

      <div className="topbar-actions">
        <label className="model-select-wrap">
          <span>当前模型</span>
          <select
            className="notranslate"
            translate="no"
            value={props.selectedModel}
            onChange={(event) => props.onModelChange(event.target.value)}
          >
            {props.models.map((item) => (
              <option key={modelId(item)} value={modelId(item)} disabled={!item.ready}>
                {item.label || modelId(item)}{item.runtime_model ? ` · ${item.runtime_model}` : ""}
              </option>
            ))}
          </select>
        </label>

        <button className={cn("status-pill", props.selectedStatus?.ready && "ready")} type="button" onClick={props.onRefresh}>
          <Circle size={10} fill="currentColor" />
          <span>{props.selectedStatus ? statusLabel(props.selectedStatus) : "未选择"}</span>
        </button>

        <button className="status-pill muted" type="button" onClick={props.onStatusToggle}>
          <Activity size={14} />
          <span>{props.readyCount} 可用</span>
        </button>

        <button className="icon-button" type="button" onClick={props.onSettings} aria-label="模型设置">
          {props.loading ? <Loader2 className="spin" size={18} /> : <Settings2 size={18} />}
        </button>
      </div>
    </header>
  );
}

function StatusDrawer(props: {
  open: boolean;
  session: ChatSession | null;
  selectedStatus?: ModelStatus;
  statuses: ModelStatus[];
  onClose: () => void;
  onRefresh: () => void;
  onViewChange: (view: WorkspaceView) => void;
}) {
  const ready = props.statuses.filter((item) => item.ready);
  if (!props.open) return null;
  return (
    <aside className="status-drawer" aria-label="模型运行状态">
      <div className="status-drawer-head">
        <div>
          <span className="eyebrow">Runtime status</span>
          <h2>模型状态</h2>
        </div>
        <button className="icon-button" type="button" onClick={props.onClose} aria-label="关闭状态面板">
          <X size={18} />
        </button>
      </div>

      {props.selectedStatus ? (
        <div className="drawer-current">
          <strong>{props.selectedStatus.label || modelId(props.selectedStatus)}</strong>
          <span>{props.selectedStatus.runtime_model || "未读取到运行模型"}</span>
          <small>{props.selectedStatus.runtime_model_source || props.selectedStatus.detail || "本地检测"}</small>
        </div>
      ) : null}

      <div className="readiness-list drawer-list">
        {props.statuses.slice(0, 8).map((item) => (
          <div key={modelId(item)} className="readiness-row">
            <Circle size={9} fill="currentColor" className={cn(item.ready ? "green" : "gray")} />
            <span>{item.label || modelId(item)}</span>
            <small>{statusLabel(item)}</small>
          </div>
        ))}
      </div>

      <dl className="metric-grid drawer-metrics">
        <div>
          <dt>消息</dt>
          <dd>{props.session?.messages?.length || props.session?.message_count || 0}</dd>
        </div>
        <div>
          <dt>可用模型</dt>
          <dd>{ready.length}</dd>
        </div>
      </dl>

      <div className="drawer-actions">
        <button className="secondary-button" type="button" onClick={props.onRefresh}>
          <RefreshCcw size={16} />
          重新检测
        </button>
        <button className="primary-button" type="button" onClick={() => props.onViewChange("models")}>
          <Settings2 size={16} />
          模型设置
        </button>
      </div>
    </aside>
  );
}

function ModelStrip(props: {
  models: ModelStatus[];
  selectedModel: string;
  onSelect: (model: string) => void;
  onConfigure: () => void;
}) {
  const visible = props.models.slice(0, 6);
  return (
    <div className="model-strip">
      <div>
        <span className="eyebrow">模型路由</span>
        <strong>每条消息手动选择，完整上下文共享</strong>
      </div>
      <div className="model-chip-row">
        {visible.map((item) => {
          const id = modelId(item);
          return (
            <button
              key={id}
              className={cn("model-chip", props.selectedModel === id && "selected", item.ready && "ready")}
              type="button"
              disabled={!item.ready}
              onClick={() => props.onSelect(id)}
            >
              <Circle size={9} fill="currentColor" />
              <span>{item.label || id}</span>
              <small>{item.runtime_model || item.type}</small>
            </button>
          );
        })}
        <button className="model-chip configure" type="button" onClick={props.onConfigure}>
          <Settings2 size={16} />
          配置模型
        </button>
      </div>
    </div>
  );
}

function MessageList(props: { messages: ChatMessage[]; loading: boolean }) {
  if (props.loading) {
    return (
      <div className="message-state">
        <Loader2 className="spin" size={22} />
        正在加载工作区
      </div>
    );
  }
  if (!props.messages.length) {
    return (
      <div className="empty-state">
        <Sparkles size={28} />
        <h2>开始一段多模型对话</h2>
        <p>选择 Codex、Claude Code、API 模型或 Agent。每次切换模型都会带上完整上下文。</p>
      </div>
    );
  }
  return (
    <div className="message-list">
      {props.messages.map((message) => (
        <MessageBubble key={message.id} message={message} />
      ))}
    </div>
  );
}

function MessageBubble({ message }: { message: ChatMessage }) {
  const isUser = message.role === "user";
  const isError = message.role === "error";
  const isStatus = message.role === "status";
  return (
    <article className={cn("message-row", isUser && "user", isError && "error", isStatus && "status")}>
      <div className="message-meta">
        <span>{isUser ? "你" : message.model || message.role}</span>
        <time>{formatDate(message.created_at)}</time>
      </div>
      <div className="message-card">
        {message.pending ? (
          <span className="pending-line">
            <Loader2 className="spin" size={16} />
            正在生成
          </span>
        ) : null}
        {message.content ? <Markdown content={message.content} /> : null}
        {message.attachments?.length ? <AttachmentList attachments={message.attachments} /> : null}
        {message.reasoning_summary ? (
          <details className="reasoning-block">
            <summary>思路摘要</summary>
            <Markdown content={message.reasoning_summary} />
          </details>
        ) : null}
        {message.agent_events?.length ? <AgentEventList events={message.agent_events} /> : null}
      </div>
    </article>
  );
}

function AttachmentList({ attachments }: { attachments: ChatMessage["attachments"] }) {
  return (
    <div className="message-attachments">
      {(attachments || []).map((attachment, index) => {
        const url = attachment.url || attachment.data_url || "#";
        const imageUrl = attachment.type?.startsWith("image/") ? url : "";
        return (
          <a className="message-attachment" key={`${attachment.name}-${index}`} href={url} target="_blank" rel="noreferrer">
            <span className="attachment-preview">
              {imageUrl ? <img src={imageUrl} alt={attachment.name || "image"} /> : fileInitial(attachment.name)}
            </span>
            <span>
              <strong>{attachment.name || "附件"}</strong>
              <small>{formatBytes(attachment.size)}</small>
            </span>
          </a>
        );
      })}
    </div>
  );
}

function AgentEventList({ events }: { events: AgentEvent[] }) {
  return (
    <details className="agent-events-block">
      <summary>工具事件 · {events.length} 条</summary>
      <div className="agent-events">
        {events.slice(-5).map((event, index) => (
          <div key={`${event.type}-${index}`} className="agent-event">
            <Wrench size={14} />
            <span>{event.label || event.tool || event.type}</span>
            {event.summary ? <small>{event.summary}</small> : null}
          </div>
        ))}
      </div>
    </details>
  );
}

function Composer(props: {
  value: string;
  attachments: DraftAttachment[];
  sending: boolean;
  selectedReady: boolean;
  fileInputRef: React.RefObject<HTMLInputElement | null>;
  stopping: boolean;
  onChange: (value: string) => void;
  onSubmit: (event?: FormEvent) => void;
  onStop: () => void;
  onFiles: (files: FileList | null) => void;
  onRemoveAttachment: (id: string) => void;
}) {
  const canSend = props.selectedReady && !props.sending && (props.value.trim() || props.attachments.length);
  return (
    <form className="composer" onSubmit={props.onSubmit}>
      {props.attachments.length ? (
        <div className="draft-attachments">
          {props.attachments.map((attachment) => (
            <div className="draft-attachment" key={attachment.id}>
              <span className="attachment-preview">
                {attachment.type.startsWith("image/") ? <img src={attachment.data_url} alt={attachment.name} /> : fileInitial(attachment.name)}
              </span>
              <span>
                <strong>{attachment.name}</strong>
                <small>{formatBytes(attachment.size)}</small>
              </span>
              <button type="button" onClick={() => props.onRemoveAttachment(attachment.id)} aria-label="移除附件">
                <X size={14} />
              </button>
            </div>
          ))}
        </div>
      ) : null}

      <div className="composer-row">
        <input
          ref={props.fileInputRef}
          type="file"
          multiple
          hidden
          onChange={(event) => props.onFiles(event.target.files)}
          accept="image/*,.txt,.md,.csv,.json,.pdf,.doc,.docx,.xls,.xlsx"
        />
        <button className="icon-button composer-tool" type="button" onClick={() => props.fileInputRef.current?.click()} aria-label="上传文件">
          <Paperclip size={19} />
        </button>
        <textarea
          value={props.value}
          placeholder={props.selectedReady ? "输入消息，或上传图片/文件后发送" : "当前模型不可用，请先配置或切换模型"}
          rows={1}
          onChange={(event) => props.onChange(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              props.onSubmit();
            }
          }}
        />
        {props.sending ? (
          <button className="stop-button" type="button" onClick={props.onStop} disabled={props.stopping}>
            <Square size={15} fill="currentColor" />
            停止
          </button>
        ) : (
          <button className="send-button" type="submit" disabled={!canSend}>
            <Send size={18} />
            发送
          </button>
        )}
      </div>
    </form>
  );
}

function Inspector(props: {
  session: ChatSession | null;
  selectedStatus?: ModelStatus;
  statuses: ModelStatus[];
  onRefresh: () => void;
  onViewChange: (view: WorkspaceView) => void;
}) {
  const ready = props.statuses.filter((item) => item.ready);
  return (
    <aside className="inspector">
      <section className="inspector-card">
        <div className="card-title">
          <BrainCircuit size={18} />
          <span>当前模型</span>
          <button className="text-button" type="button" onClick={props.onRefresh}>
            刷新
          </button>
        </div>
        {props.selectedStatus ? (
          <div className="model-detail">
            <strong>{props.selectedStatus.label || modelId(props.selectedStatus)}</strong>
            <span>{props.selectedStatus.runtime_model || "未读取到运行模型"}</span>
            <small>{props.selectedStatus.runtime_model_source || props.selectedStatus.detail || "本地检测"}</small>
            <div className="capability-tags">
              {(props.selectedStatus.capability_labels || props.selectedStatus.capabilities || []).slice(0, 6).map((item) => (
                <span key={item}>{item}</span>
              ))}
            </div>
          </div>
        ) : (
          <p className="muted-copy">尚未选择模型</p>
        )}
      </section>

      <section className="inspector-card">
        <div className="card-title">
          <ShieldCheck size={18} />
          <span>可用状态</span>
        </div>
        <div className="readiness-list">
          {props.statuses.slice(0, 6).map((item) => (
            <div key={modelId(item)} className="readiness-row">
              <Circle size={9} fill="currentColor" className={cn(item.ready ? "green" : "gray")} />
              <span>{item.label || modelId(item)}</span>
              <small>{statusLabel(item)}</small>
            </div>
          ))}
        </div>
      </section>

      <section className="inspector-card">
        <div className="card-title">
          <FileText size={18} />
          <span>上下文</span>
        </div>
        <dl className="metric-grid">
          <div>
            <dt>消息</dt>
            <dd>{props.session?.messages?.length || props.session?.message_count || 0}</dd>
          </div>
          <div>
            <dt>可用模型</dt>
            <dd>{ready.length}</dd>
          </div>
        </dl>
        <button className="wide-button" type="button" onClick={() => props.onViewChange("agents")}>
          <Bot size={16} />
          配置 Agent
        </button>
      </section>
    </aside>
  );
}

function ModelsView(props: {
  config: ModelConfigPayload | null;
  statuses: ModelStatus[];
  apiForm: ApiModelForm;
  saving: boolean;
  onRefresh: () => void;
  onFormChange: (form: ApiModelForm) => void;
  onToggleCapability: (id: string) => void;
  onSubmit: (event: FormEvent) => void;
  onSelectConfiguredModel: (model: ModelConfig) => void;
}) {
  return (
    <section className="settings-layout">
      <div className="settings-main">
        <div className="settings-heading">
          <div>
            <span className="eyebrow">检测结果</span>
            <h2>本地 CLI 与 API 模型</h2>
          </div>
          <button className="secondary-button" type="button" onClick={props.onRefresh}>
            <RefreshCcw size={16} />
            重新检测
          </button>
        </div>
        <div className="model-grid">
          {props.statuses.map((status) => (
            <StatusCard key={modelId(status)} status={status} />
          ))}
        </div>

        <div className="settings-heading compact">
          <div>
            <span className="eyebrow">已配置</span>
            <h2>本地模型注册表</h2>
          </div>
        </div>
        <div className="config-list">
          {(props.config?.models || []).map((model) => (
            <button key={model.id} type="button" className="config-row" onClick={() => props.onSelectConfiguredModel(model)}>
              <span>
                <strong>{model.label || model.id}</strong>
                <small>{model.type} · {model.model || model.base_model || model.command || "auto"}</small>
              </span>
              <ChevronRight size={18} />
            </button>
          ))}
        </div>
      </div>

      <form className="settings-form" onSubmit={props.onSubmit}>
        <div>
          <span className="eyebrow">新增或编辑</span>
          <h2>API 模型</h2>
          <p>配置 OpenAI、Anthropic 或兼容 OpenAI 协议的模型。API Key 只写入本地 `.env.local`。</p>
        </div>
        <FormField label="供应商">
          <select value={props.apiForm.provider} onChange={(event) => props.onFormChange({ ...props.apiForm, provider: event.target.value })}>
            {(props.config?.providers || []).map((provider) => (
              <option key={provider.id} value={provider.id}>
                {provider.label}
              </option>
            ))}
            {!props.config?.providers?.length ? <option value="openai">OpenAI</option> : null}
          </select>
        </FormField>
        <FormField label="模型 ID">
          <input
            value={props.apiForm.id}
            placeholder="openai-gpt-4o"
            onChange={(event) => {
              const id = event.target.value;
              props.onFormChange({
                ...props.apiForm,
                id,
                api_key_env: props.apiForm.api_key_env || generatedApiKeyEnv(id),
              });
            }}
          />
        </FormField>
        <FormField label="显示名称">
          <input value={props.apiForm.label} placeholder="GPT-4o" onChange={(event) => props.onFormChange({ ...props.apiForm, label: event.target.value })} />
        </FormField>
        <FormField label="实际模型版本">
          <input value={props.apiForm.model} placeholder="gpt-4o / claude-sonnet-4-5" onChange={(event) => props.onFormChange({ ...props.apiForm, model: event.target.value })} />
        </FormField>
        <FormField label="API Key">
          <input
            value={props.apiForm.api_key}
            placeholder="只保存在本地 .env.local"
            type="password"
            onChange={(event) => props.onFormChange({ ...props.apiForm, api_key: event.target.value })}
          />
        </FormField>
        <FormField label="API Key 环境变量">
          <input value={props.apiForm.api_key_env} onChange={(event) => props.onFormChange({ ...props.apiForm, api_key_env: event.target.value })} />
        </FormField>
        <FormField label="Base URL">
          <input value={props.apiForm.base_url} placeholder="可选，兼容服务填写" onChange={(event) => props.onFormChange({ ...props.apiForm, base_url: event.target.value })} />
        </FormField>
        <ToggleLine checked={props.apiForm.enabled} label="启用这个模型" onChange={(checked) => props.onFormChange({ ...props.apiForm, enabled: checked })} />
        <CapabilityPicker
          options={props.config?.capability_options || []}
          selected={props.apiForm.capabilities}
          onToggle={props.onToggleCapability}
        />
        <button className="primary-button" type="submit" disabled={props.saving || !props.apiForm.id || !props.apiForm.model}>
          {props.saving ? <Loader2 className="spin" size={16} /> : <Check size={16} />}
          保存模型
        </button>
      </form>
    </section>
  );
}

function AgentsView(props: {
  config: ModelConfigPayload | null;
  statuses: ModelStatus[];
  agentForm: AgentForm;
  saving: boolean;
  onFormChange: (form: AgentForm) => void;
  onToggleCapability: (id: string) => void;
  onToggleTool: (id: string) => void;
  onSubmit: (event: FormEvent) => void;
  onSelectConfiguredModel: (model: ModelConfig) => void;
}) {
  const baseModels = props.statuses.filter((item) => item.type !== "agent");
  const agents = (props.config?.models || []).filter((item) => item.type === "agent");
  return (
    <section className="settings-layout">
      <div className="settings-main">
        <div className="settings-heading">
          <div>
            <span className="eyebrow">可组合能力</span>
            <h2>Agent 从本地模型开始</h2>
          </div>
        </div>
        <div className="agent-blueprint">
          <div>
            <Terminal size={20} />
            <strong>底层优先复用 Codex / Claude Code</strong>
            <span>Agent 负责拆任务、读文件、执行工具；模型仍可选择本地 CLI 或 API。</span>
          </div>
          <div>
            <Search size={20} />
            <strong>工具能力显式配置</strong>
            <span>先让用户看见每个 Agent 能做什么，再进入聊天选择。</span>
          </div>
          <div>
            <ShieldCheck size={20} />
            <strong>权限默认收紧</strong>
            <span>本地部署场景先读文档和上下文，执行类能力后续再分级开放。</span>
          </div>
        </div>

        <div className="settings-heading compact">
          <div>
            <span className="eyebrow">已配置</span>
            <h2>Agent 列表</h2>
          </div>
        </div>
        <div className="config-list">
          {agents.map((model) => (
            <button key={model.id} type="button" className="config-row" onClick={() => props.onSelectConfiguredModel(model)}>
              <span>
                <strong>{model.label || model.id}</strong>
                <small>{model.base_model || "未选择底层模型"} · {model.tools?.length || 0} 个工具</small>
              </span>
              <ChevronRight size={18} />
            </button>
          ))}
          {!agents.length ? <div className="empty-card">还没有配置 Agent</div> : null}
        </div>
      </div>

      <form className="settings-form" onSubmit={props.onSubmit}>
        <div>
          <span className="eyebrow">新增或编辑</span>
          <h2>Agent</h2>
          <p>把本地 Codex、Claude Code 或 API 模型包装成可选择的工作流模型。</p>
        </div>
        <FormField label="Agent ID">
          <input value={props.agentForm.id} placeholder="doc-reader-agent" onChange={(event) => props.onFormChange({ ...props.agentForm, id: event.target.value })} />
        </FormField>
        <FormField label="显示名称">
          <input value={props.agentForm.label} placeholder="文档阅读 Agent" onChange={(event) => props.onFormChange({ ...props.agentForm, label: event.target.value })} />
        </FormField>
        <FormField label="底层模型">
          <select value={props.agentForm.base_model} onChange={(event) => props.onFormChange({ ...props.agentForm, base_model: event.target.value })}>
            <option value="">选择一个底层模型</option>
            {baseModels.map((model) => (
              <option key={modelId(model)} value={modelId(model)}>
                {model.label || modelId(model)}{model.runtime_model ? ` · ${model.runtime_model}` : ""}
              </option>
            ))}
          </select>
        </FormField>
        <FormField label="最大步骤">
          <input
            type="number"
            min={1}
            max={12}
            value={props.agentForm.max_steps}
            onChange={(event) => props.onFormChange({ ...props.agentForm, max_steps: Number(event.target.value) })}
          />
        </FormField>
        <ToggleLine checked={props.agentForm.enabled} label="启用这个 Agent" onChange={(checked) => props.onFormChange({ ...props.agentForm, enabled: checked })} />
        <ToolPicker selected={props.agentForm.tools} onToggle={props.onToggleTool} />
        <CapabilityPicker
          options={props.config?.capability_options || []}
          selected={props.agentForm.capabilities}
          onToggle={props.onToggleCapability}
        />
        <button className="primary-button" type="submit" disabled={props.saving || !props.agentForm.id || !props.agentForm.base_model}>
          {props.saving ? <Loader2 className="spin" size={16} /> : <Check size={16} />}
          保存 Agent
        </button>
      </form>
    </section>
  );
}

function StatusCard({ status }: { status: ModelStatus }) {
  return (
    <article className={cn("status-card", status.ready && "ready")}>
      <div className="status-card-head">
        <span className="model-type-icon">{status.type === "cli" ? <Terminal size={18} /> : status.type === "agent" ? <Bot size={18} /> : <BrainCircuit size={18} />}</span>
        <span className={cn("dot", status.ready && "ready")} />
      </div>
      <strong>{status.label || modelId(status)}</strong>
      <span>{status.runtime_model || status.model || modelId(status)}</span>
      <small>{status.detail || status.runtime_model_source || statusLabel(status)}</small>
      <div className="capability-tags">
        {(status.capability_labels || status.capabilities || []).slice(0, 4).map((item) => (
          <span key={item}>{item}</span>
        ))}
      </div>
    </article>
  );
}

function FormField({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="form-field">
      <span>{label}</span>
      {children}
    </label>
  );
}

function ToggleLine({ checked, label, onChange }: { checked: boolean; label: string; onChange: (checked: boolean) => void }) {
  return (
    <label className="toggle-line">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} />
      <span>{label}</span>
    </label>
  );
}

function CapabilityPicker(props: {
  options: Array<{ id: string; label: string }>;
  selected: string[];
  onToggle: (id: string) => void;
}) {
  const options = props.options.length
    ? props.options
    : [
        { id: "text", label: "文本" },
        { id: "vision", label: "图片" },
        { id: "files", label: "文件" },
        { id: "file_read", label: "文件读取" },
        { id: "web_search", label: "联网搜索" },
        { id: "streaming", label: "流式" },
      ];
  return (
    <div className="picker">
      <span>能力</span>
      <div>
        {options.map((option) => (
          <button
            key={option.id}
            type="button"
            className={cn("picker-chip", props.selected.includes(option.id) && "selected")}
            onClick={() => props.onToggle(option.id)}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

function ToolPicker(props: { selected: string[]; onToggle: (id: string) => void }) {
  return (
    <div className="picker">
      <span>工具</span>
      <div>
        {TOOL_OPTIONS.map((tool) => (
          <button key={tool} type="button" className={cn("picker-chip", props.selected.includes(tool) && "selected")} onClick={() => props.onToggle(tool)}>
            {tool}
          </button>
        ))}
      </div>
    </div>
  );
}

function Markdown({ content }: { content: string }) {
  return <div className="markdown" dangerouslySetInnerHTML={{ __html: renderMarkdown(content) }} />;
}

function renderMarkdown(content: string) {
  const escaped = escapeHtml(content || "");
  const withCode = escaped.replace(/```([\s\S]*?)```/g, (_match, code) => `<pre><code>${code.trim()}</code></pre>`);
  const withInline = withCode.replace(/`([^`]+)`/g, "<code>$1</code>");
  const withHeadings = withInline
    .replace(/^### (.*)$/gm, "<h3>$1</h3>")
    .replace(/^## (.*)$/gm, "<h2>$1</h2>")
    .replace(/^# (.*)$/gm, "<h1>$1</h1>");
  return withHeadings
    .split(/\n{2,}/)
    .map((block) => {
      const trimmed = block.trim();
      if (!trimmed) return "";
      if (/^<(h1|h2|h3|pre)/.test(trimmed)) return trimmed;
      if (/^- /.test(trimmed)) {
        const items = trimmed
          .split("\n")
          .map((line) => line.replace(/^- /, "").trim())
          .map((line) => `<li>${line}</li>`)
          .join("");
        return `<ul>${items}</ul>`;
      }
      return `<p>${trimmed.replace(/\n/g, "<br />")}</p>`;
    })
    .join("");
}

function chooseInitialModel(statuses: ModelStatus[], configs: ModelConfig[]) {
  return statuses.find((item) => item.ready)?.id || configs.find((item) => item.enabled)?.id || statuses[0]?.id || configs[0]?.id || "";
}

function primeForms(config: ModelConfigPayload, statuses: ModelStatus[]) {
  void config;
  void statuses;
}

function configToStatus(config: ModelConfig): ModelStatus {
  return {
    id: config.id,
    model: config.id,
    label: config.label,
    type: config.type,
    provider: config.provider,
    enabled: config.enabled,
    configured: true,
    online: false,
    ready: false,
    status: config.enabled ? "checking" : "disabled",
    detail: config.enabled ? "等待检测" : "已禁用",
    runtime_model: config.model || config.base_model,
    capabilities: config.capabilities,
    tools: config.tools,
    base_model: config.base_model,
    runtime: config.runtime,
    approval_required: config.approval_required,
    max_steps: config.max_steps,
    source: config.source,
  };
}

function findPendingAssistantIndex(messages: ChatMessage[]) {
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "assistant" && messages[index].pending) return index;
  }
  for (let index = messages.length - 1; index >= 0; index -= 1) {
    if (messages[index].role === "assistant") return index;
  }
  return -1;
}

function newLocalAssistantMessage(content: string): ChatMessage {
  return {
    id: `local-${Date.now()}`,
    role: "assistant",
    model: "assistant",
    content,
    created_at: new Date().toISOString(),
    pending: true,
  };
}

async function readDraftAttachment(file: File): Promise<DraftAttachment> {
  const dataUrl = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });
  return {
    id: `a-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    name: file.name,
    type: file.type || "application/octet-stream",
    size: file.size,
    data: dataUrl.includes(",") ? dataUrl.split(",", 2)[1] : dataUrl,
    data_url: dataUrl,
  };
}

function toggleValue(values: string[], value: string) {
  return values.includes(value) ? values.filter((item) => item !== value) : [...values, value];
}

function errorMessage(error: unknown) {
  if (error instanceof Error) return error.message;
  return String(error || "未知错误");
}

export default App;
