import { apiJson, type SessionMessage, type SessionSummary, type WaitingApproval } from "@/shared/api";

/** A long conversation is read a page at a time, newest page first (docs/PRODUCTION_REVIEW.md R27). */
export const PAGE_SIZE = 50;

const path = (threadId: string) => `/chat/sessions/${encodeURIComponent(threadId)}` as const;

/** Every domain's, so the sidebar can group them; each row says which. `shared`: and the team's, where the operator declared a domain shared (specs/031). */
export const listSessions = () => apiJson<SessionSummary[]>("/chat/sessions?domain=*&shared=true");

export const listApprovals = () => apiJson<WaitingApproval[]>("/chat/approvals?domain=*&shared=true");

export const readTranscript = (threadId: string, before?: number) =>
  apiJson<SessionMessage[]>(`${path(threadId)}/messages?limit=${PAGE_SIZE}${before === undefined ? "" : `&before=${before}`}`);
