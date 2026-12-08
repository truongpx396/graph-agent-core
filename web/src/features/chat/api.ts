import { apiFetch, apiJson, type ContextUsage, type LiveTurn, type PendingApproval, type PlaybookProgress, type Schemas } from "@/shared/api";

type TurnRequest = Pick<Schemas["ChatRequest"], "message" | "thread_id" | "images"> & Partial<Pick<Schemas["ChatRequest"], "autonomous">>;

export const startTurn = (body: TurnRequest, signal: AbortSignal) =>
  apiFetch("/chat/stream/queued", { method: "POST", json: body, signal });

export const resumeTurn = (body: Schemas["ResumeRequest"], signal: AbortSignal) =>
  apiFetch("/chat/resume", { method: "POST", json: body, signal });

export const compactThread = (body: Schemas["CompactRequest"], signal: AbortSignal) =>
  apiFetch("/chat/compact", { method: "POST", json: body, signal });

export const cancelTurn = (body: Schemas["CancelRequest"]) => apiFetch("/chat/cancel", { method: "POST", json: body });

/** A turn's events again, from after `lastEventId`: the turn runs on a worker whether or not anyone is reading. */
export const rereadTurn = (requestId: string, lastEventId: string | null, signal: AbortSignal) =>
  apiFetch(`/chat/stream/${encodeURIComponent(requestId)}`, { signal, lastEventId });

export const sendFeedback = (body: Schemas["FeedbackRequest"]) => apiFetch("/chat/feedback", { method: "POST", json: body });

export const readPendingApproval = (threadId: string) =>
  apiJson<PendingApproval | null>(`/chat/sessions/${encodeURIComponent(threadId)}/pending_approval`);

/** The query a settled turn makes stale (app/wiring.ts). */
export const CONTEXT_KEY = "context";

export const readContext = (threadId: string) => apiJson<ContextUsage>(`/chat/sessions/${encodeURIComponent(threadId)}/context`);

/** The turn a worker is running in the conversation now, whoever started it: a system run's goes to the pipeline, not to this page. */
export const readLiveTurn = (threadId: string) => apiJson<LiveTurn | null>(`/chat/sessions/${encodeURIComponent(threadId)}/live`);

/** The query a settled turn makes stale too (app/wiring.ts). */
export const STEPS_KEY = "steps";

export const readSteps = (threadId: string) => apiJson<PlaybookProgress | null>(`/chat/sessions/${encodeURIComponent(threadId)}/steps`);
