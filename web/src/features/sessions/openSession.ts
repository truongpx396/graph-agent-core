import { readPendingApproval, useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";

export async function openSession(threadId: string): Promise<void> {
  useChat.getState().open(threadId);
  // A turn paused for approval is not in the transcript: without this a reload makes it look resolved. Best effort, because a new
  // message on such a thread is refused with a clear error rather than corrupting it.
  const pending = await readPendingApproval(threadId).catch(() => null);
  if (pending) useChat.getState().restorePendingApproval(threadId, pending);
}

/** A conversation of another domain is opened in it: the server answers it under no other (and the change starts a fresh view first). */
export async function openIn(domain: string, threadId: string): Promise<void> {
  const workspace = useWorkspace.getState();
  if (domain !== workspace.domain) workspace.setDomain(domain);
  if (useChat.getState().threadId !== threadId) await openSession(threadId);
}
