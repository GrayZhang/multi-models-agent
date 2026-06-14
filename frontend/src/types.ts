export type WorkspaceView = "chat" | "agents" | "models";

export type Provider = {
  id: string;
  label: string;
};

export type CapabilityOption = {
  id: string;
  label: string;
};

export type ModelConfig = {
  id: string;
  label: string;
  type: "cli" | "api" | "agent" | string;
  enabled: boolean;
  provider?: string;
  command?: string;
  model?: string;
  api_key_env?: string;
  has_api_key?: boolean;
  base_url?: string;
  endpoint?: string;
  max_tokens?: number;
  timeout?: number;
  capabilities?: string[];
  capability_options?: CapabilityOption[];
  tools?: string[];
  base_model?: string;
  runtime?: string;
  approval_required?: string[];
  max_steps?: number;
  runtime_policy?: AgentRuntimePolicy;
  source?: string;
  editable?: boolean;
};

export type ModelConfigPayload = {
  paths: {
    env: string;
    models: string;
  };
  providers: Provider[];
  capability_options: CapabilityOption[];
  models: ModelConfig[];
};

export type ModelStatus = {
  id: string;
  model: string;
  label: string;
  type: "cli" | "api" | "agent" | string;
  provider?: string;
  enabled: boolean;
  configured: boolean;
  online: boolean;
  ready: boolean;
  status: string;
  detail?: string;
  runtime_model?: string;
  runtime_model_source?: string;
  capabilities?: string[];
  capability_labels?: string[];
  tools?: string[];
  base_model?: string;
  runtime?: string;
  approval_required?: string[];
  max_steps?: number;
  runtime_policy?: AgentRuntimePolicy;
  source?: string;
  checked_at?: string;
  command?: string;
  cli_version?: string;
  api_key_env?: string;
  has_api_key?: boolean;
  base_status?: ModelStatus;
  smoke?: boolean;
};

export type ModelStatusPayload = {
  checked_at: string;
  smoke: boolean;
  models: ModelStatus[];
};

export type Attachment = {
  id?: string;
  name: string;
  stored_name?: string;
  path?: string;
  url?: string;
  type: string;
  size: number;
  data?: string;
  data_url?: string;
  text_preview?: string;
  text_truncated?: boolean;
  ocr_engine?: string;
  ocr_text?: string;
  ocr_error?: string;
};

export type AgentEvent = {
  type: string;
  tool?: string;
  label?: string;
  action?: string;
  args?: Record<string, unknown>;
  items?: string[];
  summary?: string;
  reason?: string;
  preview?: string;
  target_model?: string;
  target_label?: string;
  capabilities?: string[];
  approval_key?: string;
};

export type WorkflowTask = {
  id: string;
  title: string;
  description?: string;
  status: "active" | "blocked" | "review" | "done" | string;
  source_message_id?: string;
  run_ids?: string[];
  approval_ids?: string[];
  learning_ids?: string[];
  created_at: string;
  updated_at: string;
};

export type WorkflowRun = {
  id: string;
  task_id?: string;
  model: string;
  status: "running" | "completed" | "failed" | "stopped" | string;
  source_message_id?: string;
  message_id?: string;
  event_count?: number;
  events?: AgentEvent[];
  approval_ids?: string[];
  recovery_of?: string;
  summary?: string;
  error?: string;
  started_at: string;
  updated_at?: string;
  finished_at?: string;
};

export type WorkflowApproval = {
  id: string;
  task_id?: string;
  run_id?: string;
  approval_key?: string;
  action: string;
  args?: Record<string, unknown>;
  reason: string;
  status: "pending" | "approved" | "rejected" | string;
  note?: string;
  created_at: string;
  updated_at: string;
};

export type WorkflowLearning = {
  id: string;
  task_id?: string;
  run_id?: string;
  title: string;
  content: string;
  status: "draft" | "saved" | string;
  created_at: string;
  updated_at: string;
};

export type ChatMessage = {
  id: string;
  role: "user" | "assistant" | "error" | "status" | string;
  model?: string;
  content: string;
  created_at: string;
  attachments?: Attachment[];
  reasoning_summary?: string;
  agent_events?: AgentEvent[];
  pending?: boolean;
  source?: unknown;
  task_id?: string;
  run_id?: string;
  approval_id?: string;
  learning_id?: string;
};

export type ChatSession = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  status: "idle" | "running" | string;
  messages?: ChatMessage[];
  message_count?: number;
  active_model?: string;
  active_started_at?: string;
  tasks?: WorkflowTask[];
  runs?: WorkflowRun[];
  approvals?: WorkflowApproval[];
  learnings?: WorkflowLearning[];
};

export type DraftAttachment = Attachment & {
  id: string;
  data: string;
  data_url: string;
};

export type StreamEvent = {
  event: string;
  data: Record<string, unknown>;
};

export type AgentRuntimeMode = "read_only" | "sandbox" | "project" | "auto";

export type AgentRuntimePolicy = {
  mode: AgentRuntimeMode;
  resolved_mode?: AgentRuntimeMode;
  workspace_root: string;
  sandbox_root: string;
  network_policy: "disabled" | "localhost" | "internet";
  blocked_paths: string[];
  command_allowlist: string[];
  approval_required: string[];
  mode_reason?: string;
};

export type ApiModelForm = {
  provider: string;
  id: string;
  label: string;
  model: string;
  api_key: string;
  api_key_env: string;
  base_url: string;
  enabled: boolean;
  capabilities: string[];
};

export type AgentForm = {
  id: string;
  label: string;
  base_model: string;
  max_steps: number;
  enabled: boolean;
  tools: string[];
  capabilities: string[];
  runtime_policy: AgentRuntimePolicy;
};
