import type {
  AgentForm,
  AgentRuntimePolicy,
  ApiModelForm,
  ChatSession,
  DraftAttachment,
  ModelConfigPayload,
  ModelStatusPayload,
  StreamEvent,
} from "./types";

async function json<T>(response: Response): Promise<T> {
  const payload = await response.json();
  if (!response.ok) {
    throw new Error(payload?.error || `Request failed: ${response.status}`);
  }
  return payload as T;
}

export async function fetchModelStatuses(includeDisabled = false, smoke = false) {
  const path = includeDisabled
    ? `/api/models/doctor?include_disabled=1${smoke ? "&smoke=1" : ""}`
    : "/api/models/status";
  return json<ModelStatusPayload>(await fetch(path));
}

export async function fetchModelConfig() {
  return json<ModelConfigPayload>(await fetch("/api/config/models"));
}

export async function saveApiModel(payload: ApiModelForm) {
  return json<ModelConfigPayload>(
    await fetch("/api/config/models", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  );
}

export async function saveAgentModel(payload: AgentForm) {
  return json<ModelConfigPayload>(
    await fetch("/api/config/agents", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  );
}

export async function fetchSessions() {
  return json<ChatSession[]>(await fetch("/api/chat/sessions"));
}

export async function createSession(title = "新对话") {
  return json<ChatSession>(
    await fetch("/api/chat/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }),
  );
}

export async function fetchSession(id: string) {
  return json<ChatSession>(await fetch(`/api/chat/session/${encodeURIComponent(id)}`));
}

export async function stopSession(id: string) {
  return json<ChatSession>(
    await fetch(`/api/chat/session/${encodeURIComponent(id)}/stop`, {
      method: "POST",
    }),
  );
}

export async function createWorkflowTask(sessionId: string, title = "") {
  return json<ChatSession>(
    await fetch(`/api/chat/session/${encodeURIComponent(sessionId)}/task`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title }),
    }),
  );
}

export async function decideWorkflowApproval(sessionId: string, approvalId: string, status: "approved" | "rejected", note = "") {
  return json<ChatSession>(
    await fetch(`/api/chat/session/${encodeURIComponent(sessionId)}/approval/${encodeURIComponent(approvalId)}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ status, note }),
    }),
  );
}

export async function recoverWorkflowRun(sessionId: string, runId: string) {
  return json<ChatSession>(
    await fetch(`/api/chat/session/${encodeURIComponent(sessionId)}/run/${encodeURIComponent(runId)}/recover`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({}),
    }),
  );
}

export async function saveWorkflowLearning(sessionId: string, runId = "") {
  return json<ChatSession>(
    await fetch(`/api/chat/session/${encodeURIComponent(sessionId)}/learning`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ run_id: runId }),
    }),
  );
}

export async function sendMessageFallback(params: {
  sessionId: string;
  content: string;
  model: string;
  attachments: DraftAttachment[];
  runtimePolicyOverride?: Partial<AgentRuntimePolicy>;
}) {
  return json<ChatSession>(
    await fetch(`/api/chat/session/${encodeURIComponent(params.sessionId)}/message`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        content: params.content,
        model: params.model,
        attachments: params.attachments.map(({ id: _id, data_url: _dataUrl, ...attachment }) => attachment),
        runtime_policy_override: params.runtimePolicyOverride,
      }),
    }),
  );
}

export async function sendMessageStream(params: {
  sessionId: string;
  content: string;
  model: string;
  attachments: DraftAttachment[];
  runtimePolicyOverride?: Partial<AgentRuntimePolicy>;
  signal: AbortSignal;
  onEvent: (event: StreamEvent) => void;
}) {
  const response = await fetch(`/api/chat/session/${encodeURIComponent(params.sessionId)}/message/stream`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      content: params.content,
      model: params.model,
      attachments: params.attachments.map(({ id: _id, data_url: _dataUrl, ...attachment }) => attachment),
      runtime_policy_override: params.runtimePolicyOverride,
    }),
    signal: params.signal,
  });

  if (!response.ok) throw new Error("stream request failed");
  if (!response.body) throw new Error("stream body unsupported");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const parsed = consumeSseBuffer(buffer);
    buffer = parsed.buffer;
    parsed.events.forEach(params.onEvent);
  }

  buffer += decoder.decode();
  consumeSseBuffer(buffer, true).events.forEach(params.onEvent);
}

export function consumeSseBuffer(input: string, flush = false) {
  const normalized = input.replace(/\r\n/g, "\n");
  const events: StreamEvent[] = [];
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

function parseSseBlock(block: string): StreamEvent | null {
  const lines = String(block || "").split("\n");
  let event = "message";
  const data: string[] = [];
  lines.forEach((line) => {
    if (line.startsWith("event:")) {
      event = line.slice(6).trim() || "message";
    } else if (line.startsWith("data:")) {
      data.push(line.slice(5).trimStart());
    }
  });
  if (!data.length) return null;
  try {
    return { event, data: JSON.parse(data.join("\n")) as Record<string, unknown> };
  } catch {
    return null;
  }
}
