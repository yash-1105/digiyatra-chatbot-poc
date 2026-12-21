/**
 * Browser-local conversation history (anonymous users; no accounts, no server archive).
 *
 * - Stored in localStorage on THIS browser/device only, for RETENTION_DAYS, bounded by
 *   MAX_MESSAGES / MAX_BYTES; expired messages are pruned on every load and save.
 * - A message with personal data is rejected before it is sent, so it never gets here. Stored history is
 *   screened again when it is loaded: what an older version saved is replaced by a placeholder.
 * - A question is written to storage only after the server has accepted and answered it.
 * - No API keys, tokens or cookies are ever written here.
 */

import { screenMessage, screenOutput } from "@/lib/privacy/screen";

export const STORAGE_KEY = "dy-chat-history-v1";
export const LEGACY_SESSION_KEY = "dy-poc-chat";
export const RETENTION_DAYS = 7;
export const RETENTION_MS = RETENTION_DAYS * 24 * 60 * 60 * 1000;
export const MAX_MESSAGES = 60;
export const MAX_BYTES = 150_000;
export const NOT_SAVED = "[Message not saved: it may contain personal information]";

/** What may be shown and stored of a message. Everything enters the conversation through this check. */
export function persistable(role: "user" | "assistant", content: string, earlier: readonly string[] = []): string {
  const found = role === "user" ? screenMessage(content, earlier) : screenOutput(content);
  return found.length > 0 ? NOT_SAVED : content;
}

export interface StoredMessageLike {
  id: string;
  role: "user" | "assistant";
  content: string;
  createdAt: number;
}

export function prune<T extends StoredMessageLike>(messages: T[], now = Date.now()): T[] {
  return messages.filter((m) => now - m.createdAt <= RETENTION_MS && m.createdAt <= now + 60_000).slice(-MAX_MESSAGES);
}

export function validMessage(m: unknown): m is StoredMessageLike {
  if (typeof m !== "object" || m === null) return false;
  const r = m as Record<string, unknown>;
  return typeof r.id === "string" && r.id.length <= 80 && (r.role === "user" || r.role === "assistant") &&
    typeof r.content === "string" && r.content.length <= 8000 && typeof r.createdAt === "number" && Number.isFinite(r.createdAt);
}
