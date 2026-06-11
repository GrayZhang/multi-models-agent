import { clsx, type ClassValue } from "clsx";
import { twMerge } from "tailwind-merge";
import type { ModelStatus } from "../types";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function formatDate(value?: string) {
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

export function formatBytes(value?: number) {
  const size = Number(value || 0);
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

export function capabilityText(capabilities?: string[]) {
  const labels: Record<string, string> = {
    text: "文本",
    vision: "图片",
    files: "文件",
    file_read: "文件读取",
    web_search: "联网搜索",
    web_fetch: "网页抓取",
    streaming: "流式",
  };
  const list = Array.from(new Set(capabilities || []))
    .map((item) => labels[item] || item)
    .filter(Boolean);
  return list.length ? list.join(" / ") : "未声明";
}

export function statusLabel(status?: Partial<ModelStatus>) {
  if (!status) return "未知";
  if (status.ready || status.online) return "在线";
  if (status.status === "unconfigured") return "未配置";
  if (status.status === "disabled") return "已禁用";
  if (status.status === "checking") return "检测中";
  return "离线";
}

export function modelId(status: Partial<ModelStatus>) {
  return status.id || status.model || "";
}

export function fileInitial(name?: string) {
  return (name || "F").trim().charAt(0).toUpperCase();
}

export function generatedApiKeyEnv(modelIdValue: string) {
  const normalized = String(modelIdValue || "api_model")
    .replace(/[^A-Za-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toUpperCase();
  return `AI_DEBATE_${normalized || "API_MODEL"}_API_KEY`;
}

export function truncateMiddle(value: string, max = 42) {
  if (value.length <= max) return value;
  const left = Math.ceil((max - 1) / 2);
  const right = Math.floor((max - 1) / 2);
  return `${value.slice(0, left)}…${value.slice(-right)}`;
}

export function escapeHtml(value: string) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}
