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
  createWorkflowTask,
  decideWorkflowApproval,
  fetchModelConfig,
  fetchModelStatuses,
  fetchSession,
  fetchSessions,
  recoverWorkflowRun,
  saveAgentModel,
  saveApiModel,
  saveWorkflowLearning,
  sendMessageStream,
  stopSession,
} from "./api";
import type {
  AgentEvent,
  AgentForm,
  AgentRuntimeMode,
  AgentRuntimePolicy,
  ApiModelForm,
  ChatMessage,
  ChatSession,
  DraftAttachment,
  ModelConfig,
  ModelConfigPayload,
  ModelStatus,
  ModelStatusPayload,
  WorkflowApproval,
  WorkflowRun,
  WorkflowTask,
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
const TOOL_OPTIONS = [
  { id: "app.get_state", label: "应用状态" },
  { id: "models.status", label: "模型状态" },
  { id: "project.search", label: "项目搜索" },
  { id: "project.read", label: "文件读取" },
  { id: "chat.summarize", label: "会话摘要" },
  { id: "ai.delegate", label: "AI 自动补位" },
  { id: "fs.write", label: "写文件" },
  { id: "fs.patch", label: "打补丁" },
  { id: "shell.run", label: "运行命令" },
  { id: "web.start", label: "启动 Web" },
  { id: "web.check", label: "检查 Web" },
];
const RUNTIME_MODE_OPTIONS: Array<{ id: AgentRuntimeMode; label: string; description: string }> = [
  { id: "auto", label: "自动", description: "按本轮指令选择" },
  { id: "read_only", label: "只读", description: "只分析不改文件" },
  { id: "sandbox", label: "沙箱", description: "在副本里试" },
  { id: "project", label: "项目目录", description: "直接改当前项目" },
];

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

const DEFAULT_RUNTIME_POLICY: AgentRuntimePolicy = {
  mode: "auto",
  workspace_root: "/Users/fill/Documents/Codex/codex-to-claude",
  sandbox_root: ".agent_sandbox",
  network_policy: "localhost",
  blocked_paths: [
    ".env",
    ".env.local",
    ".git",
    ".agent_sandbox",
    "chats",
    "debates",
    "logs",
    "web_inputs",
    "video",
    "config/models.local.toml",
    "frontend/node_modules",
    "frontend/dist",
  ],
  command_allowlist: [
    "./scripts/doctor.sh",
    "./scripts/bootstrap.sh",
    "npm run build",
    "python3 -m py_compile",
    "git status",
    "git diff",
  ],
  approval_required: ["doctor_smoke", "destructive_shell", "sensitive_paths"],
};

const DEFAULT_AGENT_FORM: AgentForm = {
  id: "",
  label: "",
  base_model: "",
  max_steps: 6,
  enabled: true,
  tools: [
    "app.get_state",
    "models.status",
    "project.search",
    "chat.summarize",
    "ai.delegate",
    "fs.write",
    "fs.patch",
    "shell.run",
    "web.start",
    "web.check",
  ],
  capabilities: ["text", "files", "file_read", "streaming", "web_search", "web_fetch"],
  runtime_policy: DEFAULT_RUNTIME_POLICY,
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
  const [turnRuntimeMode, setTurnRuntimeMode] = useState<AgentRuntimeMode | "default">("default");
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
        runtimePolicyOverride: selectedStatus?.type === "agent" ? runtimePolicyOverrideForTurn(turnRuntimeMode) : undefined,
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

  async function handleCreateTask() {
    if (!session) return;
    try {
      const next = await createWorkflowTask(session.id);
      mergeSession(next);
      setNotice("当前对话已升级为任务。");
    } catch (error) {
      setNotice(errorMessage(error));
    }
  }

  async function handleDecideApproval(approval: WorkflowApproval, status: "approved" | "rejected", recover = false) {
    if (!session) return;
    try {
      const decided = await decideWorkflowApproval(session.id, approval.id, status);
      mergeSession(decided);
      if (status === "approved" && recover && approval.run_id) {
        setSending(true);
        const recovered = await recoverWorkflowRun(session.id, approval.run_id);
        mergeSession(recovered);
        await pollSessionUntilIdle(session.id);
      }
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      if (status === "approved" && recover) setSending(false);
    }
  }

  async function handleRecoverRun(run: WorkflowRun) {
    if (!session || !run.id) return;
    try {
      setSending(true);
      const next = await recoverWorkflowRun(session.id, run.id);
      mergeSession(next);
      await pollSessionUntilIdle(session.id);
    } catch (error) {
      setNotice(errorMessage(error));
    } finally {
      setSending(false);
    }
  }

  async function handleSaveLearning(run?: WorkflowRun) {
    if (!session) return;
    try {
      const next = await saveWorkflowLearning(session.id, run?.id || "");
      mergeSession(next);
      setNotice("已把本轮经验保存到当前对话。");
    } catch (error) {
      setNotice(errorMessage(error));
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

  async function pollSessionUntilIdle(sessionId: string) {
    for (let attempt = 0; attempt < 90; attempt += 1) {
      await delay(1000);
      const next = await fetchSession(sessionId);
      mergeSession(next);
      if (next.status !== "running") return;
    }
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

  function updateAgentRuntimePolicy(patch: Partial<AgentRuntimePolicy>) {
    setAgentForm((form) => ({
      ...form,
      runtime_policy: normalizeRuntimePolicy({ ...form.runtime_policy, ...patch }),
    }));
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
        runtime_policy: normalizeRuntimePolicy(agentForm.runtime_policy),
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
        runtime_policy: normalizeRuntimePolicy(model.runtime_policy),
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
              <WorkflowBar
                session={session}
                onCreateTask={() => void handleCreateTask()}
                onOpenWorkflow={() => setStatusOpen(true)}
              />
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
                selectedStatus={selectedStatus}
                turnRuntimeMode={turnRuntimeMode}
                onTurnRuntimeModeChange={setTurnRuntimeMode}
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
              onCreateTask={() => void handleCreateTask()}
              onDecideApproval={(approval, status, recover) => void handleDecideApproval(approval, status, recover)}
              onRecoverRun={(run) => void handleRecoverRun(run)}
              onSaveLearning={(run) => void handleSaveLearning(run)}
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
            onRuntimePolicyChange={updateAgentRuntimePolicy}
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
  onCreateTask: () => void;
  onDecideApproval: (approval: WorkflowApproval, status: "approved" | "rejected", recover: boolean) => void;
  onRecoverRun: (run: WorkflowRun) => void;
  onSaveLearning: (run?: WorkflowRun) => void;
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

      <WorkflowPanel
        session={props.session}
        onCreateTask={props.onCreateTask}
        onDecideApproval={props.onDecideApproval}
        onRecoverRun={props.onRecoverRun}
        onSaveLearning={props.onSaveLearning}
      />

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

function WorkflowPanel(props: {
  session: ChatSession | null;
  onCreateTask: () => void;
  onDecideApproval: (approval: WorkflowApproval, status: "approved" | "rejected", recover: boolean) => void;
  onRecoverRun: (run: WorkflowRun) => void;
  onSaveLearning: (run?: WorkflowRun) => void;
}) {
  const task = activeWorkflowTask(props.session);
  const run = latestWorkflowRun(props.session);
  const approvals = pendingWorkflowApprovals(props.session);
  const learnings = props.session?.learnings || [];
  return (
    <section className="workflow-panel">
      <div className="card-title">
        <FileText size={18} />
        <span>任务与运行</span>
      </div>

      <div className="workflow-card compact">
        <span className="eyebrow">当前任务</span>
        {task ? (
          <>
            <strong>{task.title}</strong>
            <small>{workflowStatusLabel(task.status)} · {task.run_ids?.length || 0} 个 Run</small>
          </>
        ) : (
          <>
            <strong>未升级任务</strong>
            <small>聊天仍可正常使用，长任务可升级后追踪。</small>
            <button className="wide-button" type="button" onClick={props.onCreateTask}>
              <Plus size={15} />
              升级当前对话
            </button>
          </>
        )}
      </div>

      {run ? (
        <div className="workflow-card compact">
          <span className="eyebrow">最近 Run</span>
          <strong>{run.model}</strong>
          <small>{workflowStatusLabel(run.status)} · 事件 {run.event_count || run.events?.length || 0} 条</small>
          {run.error ? <small className="danger-copy">{run.error}</small> : null}
          <div className="workflow-card-actions">
            {run.status === "failed" || run.status === "stopped" || approvals.some((item) => item.run_id === run.id) ? (
              <button className="secondary-button" type="button" onClick={() => props.onRecoverRun(run)}>
                <RefreshCcw size={15} />
                恢复运行
              </button>
            ) : null}
            {run.status === "completed" ? (
              <button className="secondary-button" type="button" onClick={() => props.onSaveLearning(run)}>
                <Check size={15} />
                保存经验
              </button>
            ) : null}
          </div>
        </div>
      ) : null}

      {approvals.length ? (
        <div className="workflow-list">
          <span className="eyebrow">待审批</span>
          {approvals.map((approval) => (
            <div className="approval-card" key={approval.id}>
              <strong>{approval.action}</strong>
              <small>{approval.reason}</small>
              <div className="workflow-card-actions">
                <button className="primary-button" type="button" onClick={() => props.onDecideApproval(approval, "approved", true)}>
                  <Check size={15} />
                  批准并恢复
                </button>
                <button className="secondary-button danger" type="button" onClick={() => props.onDecideApproval(approval, "rejected", false)}>
                  <X size={15} />
                  拒绝
                </button>
              </div>
            </div>
          ))}
        </div>
      ) : null}

      {learnings.length ? (
        <div className="workflow-list">
          <span className="eyebrow">已保存经验</span>
          {learnings.slice(-3).map((learning) => (
            <div className="learning-row" key={learning.id}>
              <strong>{learning.title}</strong>
              <small>{formatDate(learning.created_at)}</small>
            </div>
          ))}
        </div>
      ) : null}
    </section>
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

function WorkflowBar(props: {
  session: ChatSession | null;
  onCreateTask: () => void;
  onOpenWorkflow: () => void;
}) {
  const task = activeWorkflowTask(props.session);
  const run = latestWorkflowRun(props.session);
  const approvals = pendingWorkflowApprovals(props.session);
  const learnings = props.session?.learnings || [];
  return (
    <section className="workflow-bar">
      <div>
        <span className="eyebrow">Agent 工作流</span>
        <strong>{task?.title || "聊天优先，需要时升级任务"}</strong>
      </div>
      <div className="workflow-metrics">
        <span>{run ? `Run ${run.status}` : "暂无 Run"}</span>
        <span>{approvals.length} 待审批</span>
        <span>{learnings.length} 经验</span>
      </div>
      <div className="workflow-actions">
        {!task ? (
          <button className="secondary-button" type="button" onClick={props.onCreateTask}>
            <Plus size={15} />
            升级为任务
          </button>
        ) : null}
        <button className="secondary-button" type="button" onClick={props.onOpenWorkflow}>
          <ShieldCheck size={15} />
          查看工作流
        </button>
      </div>
    </section>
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
            {agentEventIcon(event)}
            <span>{agentEventTitle(event)}</span>
            {event.summary ? <small>{event.summary}</small> : null}
            {event.capabilities?.length ? <small>能力：{capabilityText(event.capabilities)}</small> : null}
            {event.preview ? <pre>{event.preview}</pre> : null}
          </div>
        ))}
      </div>
    </details>
  );
}

function agentEventIcon(event: AgentEvent) {
  if (event.type.startsWith("agent_delegate")) return <Sparkles size={14} />;
  if (event.type === "capability_gap") return <ShieldCheck size={14} />;
  return <Wrench size={14} />;
}

function agentEventTitle(event: AgentEvent) {
  const target = event.target_label || event.target_model;
  if (event.type === "agent_delegate" && target) return `${event.label || "AI 自动补位"} -> ${target}`;
  if (event.type === "agent_delegate_result" && target) return `${event.label || "AI 补位结果"} · ${target}`;
  if (event.type === "agent_delegate_error" && target) return `${event.label || "AI 补位失败"} · ${target}`;
  return event.label || event.tool || event.type;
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
  selectedStatus?: ModelStatus;
  turnRuntimeMode: AgentRuntimeMode | "default";
  onTurnRuntimeModeChange: (mode: AgentRuntimeMode | "default") => void;
}) {
  const composingRef = useRef(false);
  const lastCompositionEndRef = useRef(0);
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

      {props.selectedStatus?.type === "agent" ? (
        <RuntimeModeStrip
          value={props.turnRuntimeMode}
          defaultMode={props.selectedStatus.runtime_policy?.mode || "auto"}
          onChange={props.onTurnRuntimeModeChange}
        />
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
          onCompositionStart={() => {
            composingRef.current = true;
          }}
          onCompositionEnd={() => {
            composingRef.current = false;
            lastCompositionEndRef.current = Date.now();
          }}
          onKeyDown={(event) => {
            if (event.key === "Enter" && !event.shiftKey) {
              const nativeEvent = event.nativeEvent as KeyboardEvent;
              const recentlyComposed = Date.now() - lastCompositionEndRef.current < 50;
              if (composingRef.current || nativeEvent.isComposing || event.keyCode === 229 || recentlyComposed) {
                return;
              }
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

function RuntimeModeStrip(props: {
  value: AgentRuntimeMode | "default";
  defaultMode: AgentRuntimeMode;
  onChange: (mode: AgentRuntimeMode | "default") => void;
}) {
  return (
    <div className="runtime-strip" aria-label="本轮 Agent 权限">
      <span>本轮权限</span>
      <button
        type="button"
        className={cn("runtime-chip", props.value === "default" && "selected")}
        onClick={() => props.onChange("default")}
      >
        跟随默认
        <small>{runtimeModeLabel(props.defaultMode)}</small>
      </button>
      {RUNTIME_MODE_OPTIONS.map((option) => (
        <button
          key={option.id}
          type="button"
          className={cn("runtime-chip", props.value === option.id && "selected")}
          onClick={() => props.onChange(option.id)}
          title={option.description}
        >
          {option.label}
        </button>
      ))}
    </div>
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
  onRuntimePolicyChange: (patch: Partial<AgentRuntimePolicy>) => void;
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
                <small>{model.base_model || "未选择底层模型"} · {runtimeModeLabel(model.runtime_policy?.mode || "auto")} · {model.tools?.length || 0} 个工具</small>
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
        <RuntimePolicyEditor policy={props.agentForm.runtime_policy} onChange={props.onRuntimePolicyChange} />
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

function RuntimePolicyEditor(props: {
  policy: AgentRuntimePolicy;
  onChange: (patch: Partial<AgentRuntimePolicy>) => void;
}) {
  const policy = normalizeRuntimePolicy(props.policy);
  return (
    <section className="runtime-policy-card">
      <div className="runtime-policy-head">
        <span className="eyebrow">运行空间</span>
        <strong>Agent 运行策略</strong>
      </div>
      <FormField label="默认模式">
        <select value={policy.mode} onChange={(event) => props.onChange({ mode: event.target.value as AgentRuntimeMode })}>
          {RUNTIME_MODE_OPTIONS.map((option) => (
            <option key={option.id} value={option.id}>
              {option.label} · {option.description}
            </option>
          ))}
        </select>
      </FormField>
      <FormField label="项目目录">
        <input value={policy.workspace_root} onChange={(event) => props.onChange({ workspace_root: event.target.value })} />
      </FormField>
      <FormField label="沙箱目录">
        <input value={policy.sandbox_root} onChange={(event) => props.onChange({ sandbox_root: event.target.value })} />
      </FormField>
      <FormField label="联网策略">
        <select value={policy.network_policy} onChange={(event) => props.onChange({ network_policy: event.target.value as AgentRuntimePolicy["network_policy"] })}>
          <option value="disabled">禁用</option>
          <option value="localhost">仅本地</option>
          <option value="internet">允许联网</option>
        </select>
      </FormField>
      <FormField label="保护路径">
        <textarea
          rows={5}
          value={policy.blocked_paths.join("\n")}
          onChange={(event) => props.onChange({ blocked_paths: parseLines(event.target.value) })}
        />
      </FormField>
      <FormField label="命令白名单">
        <textarea
          rows={4}
          value={policy.command_allowlist.join("\n")}
          onChange={(event) => props.onChange({ command_allowlist: parseLines(event.target.value) })}
        />
      </FormField>
      <small className="runtime-policy-note">
        设置保存后立即成为默认策略；正在生成中的回复使用开始时的权限快照。
      </small>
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
          <button key={tool.id} type="button" className={cn("picker-chip", props.selected.includes(tool.id) && "selected")} onClick={() => props.onToggle(tool.id)}>
            {tool.label}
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

function runtimePolicyOverrideForTurn(mode: AgentRuntimeMode | "default"): Partial<AgentRuntimePolicy> | undefined {
  if (mode === "default") return undefined;
  return { mode };
}

function normalizeRuntimePolicy(policy?: Partial<AgentRuntimePolicy>): AgentRuntimePolicy {
  const mode = isRuntimeMode(policy?.mode) ? policy.mode : DEFAULT_RUNTIME_POLICY.mode;
  const networkPolicy = ["disabled", "localhost", "internet"].includes(policy?.network_policy || "")
    ? policy?.network_policy
    : DEFAULT_RUNTIME_POLICY.network_policy;
  return {
    ...DEFAULT_RUNTIME_POLICY,
    ...policy,
    mode,
    network_policy: networkPolicy as AgentRuntimePolicy["network_policy"],
    blocked_paths: normalizeTextList(policy?.blocked_paths, DEFAULT_RUNTIME_POLICY.blocked_paths),
    command_allowlist: normalizeTextList(policy?.command_allowlist, DEFAULT_RUNTIME_POLICY.command_allowlist),
    approval_required: normalizeTextList(policy?.approval_required, DEFAULT_RUNTIME_POLICY.approval_required),
  };
}

function normalizeTextList(value: unknown, fallback: string[]) {
  if (!Array.isArray(value)) return fallback;
  const result = value.map((item) => String(item || "").trim()).filter(Boolean);
  return result.length ? result : fallback;
}

function parseLines(value: string) {
  return value
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
}

function isRuntimeMode(value: unknown): value is AgentRuntimeMode {
  return RUNTIME_MODE_OPTIONS.some((option) => option.id === value);
}

function runtimeModeLabel(mode: string) {
  return RUNTIME_MODE_OPTIONS.find((option) => option.id === mode)?.label || mode;
}

function activeWorkflowTask(session: ChatSession | null): WorkflowTask | undefined {
  const tasks = session?.tasks || [];
  return [...tasks].reverse().find((task) => ["active", "blocked", "review"].includes(task.status)) || tasks[tasks.length - 1];
}

function latestWorkflowRun(session: ChatSession | null): WorkflowRun | undefined {
  const runs = session?.runs || [];
  return runs[runs.length - 1];
}

function pendingWorkflowApprovals(session: ChatSession | null): WorkflowApproval[] {
  return (session?.approvals || []).filter((approval) => approval.status === "pending");
}

function workflowStatusLabel(status: string) {
  const labels: Record<string, string> = {
    active: "进行中",
    review: "待审批",
    blocked: "受阻",
    done: "完成",
    running: "运行中",
    completed: "已完成",
    failed: "失败",
    stopped: "已停止",
    pending: "待审批",
    approved: "已批准",
    rejected: "已拒绝",
  };
  return labels[status] || status;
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
    runtime_policy: config.runtime_policy,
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

function delay(ms: number) {
  return new Promise((resolve) => window.setTimeout(resolve, ms));
}

export default App;
