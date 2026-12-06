import { type Access, readPendingApproval, useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";

/** What a list row says the person may do: null for their own conversation (everything), else what the team's rule gave them (specs/031). */
export const accessOf = (row: { shared?: boolean; can_send?: boolean; can_approve?: boolean }): Access | null =>
  row.shared ? { canSend: row.can_send ?? false, canApprove: row.can_approve ?? false } : null;

export async function openSession(threadId: string, access: Access | null = null): Promise<void> {
  useChat.getState().open(threadId, access);
  // A turn paused for approval is not in the transcript: without this a reload makes it look resolved. Best effort, because a new
  // message on such a thread is refused with a clear error rather than corrupting it.
  const pending = await readPendingApproval(threadId).catch(() => null);
  if (pending) useChat.getState().restorePendingApproval(threadId, pending);
}

/** A conversation of another domain is opened in it: the server answers it under no other (and the change starts a fresh view first). */
export async function openIn(domain: string, threadId: string, access: Access | null = null): Promise<void> {
  const workspace = useWorkspace.getState();
  if (domain !== workspace.domain) workspace.setDomain(domain);
  if (useChat.getState().threadId !== threadId) await openSession(threadId, access);
}
