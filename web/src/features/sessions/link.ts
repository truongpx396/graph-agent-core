// A conversation's own address, `#/c/<domain>/<thread>` (specs/034, Part 4): what a Slack notice links to (app/adapters/outbound/notify/team_channel.py
// `conversation_link`), and what a notice opens. The server decides what the person may do with it; the list only says so ahead of time.
import { useEffect, useSyncExternalStore } from "react";
import type { Access } from "@/features/chat";
import type { SessionSummary } from "@/shared/api";
import { sessionStore } from "@/shared/lib/storage";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";

const LINK = /^#\/c\/([^/]+)\/(.+)$/;
/** Kept across a sign-in, which leaves the page and comes back to `/`. */
const PENDING_KEY = "graph-agent-core:pending-conversation";
/** Not in the person's list: someone else's they may not open, or one the list has not caught up with. The server refuses what is not theirs to do. */
const READ_ONLY: Access = { canSend: false, canApprove: false };

export function parseLink(hash: string): { domain: string; threadId: string } | null {
  const match = LINK.exec(hash);
  if (!match?.[1] || !match[2]) return null;
  try {
    return { domain: decodeURIComponent(match[1]), threadId: decodeURIComponent(match[2]) };
  } catch {
    return null; // a malformed escape: not an address this app wrote
  }
}

/** Opens a conversation in its domain with what the person's list says they may do. */
export function openLinked(domain: string, threadId: string, sessions: readonly SessionSummary[]): Promise<void> {
  const listed = sessions.find((session) => session.thread_id === threadId);
  return openIn(listed?.domain ?? domain, threadId, listed ? accessOf(listed) : READ_ONLY);
}

const subscribe = (notify: () => void) => {
  window.addEventListener("hashchange", notify);
  return () => window.removeEventListener("hashchange", notify);
};

/** Follows a conversation's address once the person's list and the domains are known, then clears it, so the back button and a reload do not open it again. */
export function useConversationLink(enabled: boolean, domains: readonly string[]): void {
  const hash = useSyncExternalStore(subscribe, () => window.location.hash, () => "");
  const { data: sessions, isSuccess } = useSessions(enabled);
  const known = domains.join(",");
  useEffect(() => {
    if (parseLink(hash)) sessionStore.set(PENDING_KEY, hash);
    const link = parseLink(sessionStore.get(PENDING_KEY) ?? "");
    if (!link || !enabled || !isSuccess || known === "") return;
    sessionStore.remove(PENDING_KEY);
    if (parseLink(window.location.hash)) window.history.replaceState(null, "", window.location.pathname + window.location.search);
    if (known.split(",").includes(link.domain)) void openLinked(link.domain, link.threadId, sessions);
  }, [hash, enabled, isSuccess, sessions, known]);
}
