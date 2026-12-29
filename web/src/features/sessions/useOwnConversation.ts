import { useCallback, useEffect, useRef } from "react";
import { useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";
import { isSystemRun } from "./runTitle";

/**
 * Whether what is open is a run a pipeline started, and the way out of it. A run is read and answered as a conversation is, but it is not the person's: it belongs to
 * System runs, and "Chat" goes back to what they had open before it (CHANNEL_PATTERNS.md 220).
 */
export function useOwnConversation(enabled: boolean): { runOpen: boolean; resume: () => void } {
  const threadId = useChat((state) => state.threadId);
  const domain = useWorkspace((state) => state.domain);
  const { data: sessions = [] } = useSessions(enabled);
  const runOpen = isSystemRun(threadId);
  const own = useRef<{ domain: string; threadId: string } | null>(null);
  useEffect(() => {
    if (!runOpen) own.current = { domain, threadId };
  }, [runOpen, domain, threadId]);
  const resume = useCallback(() => {
    const last = own.current;
    const listed = sessions.find((session) => session.thread_id === last?.threadId);
    if (last && listed) {
      void openIn(listed.domain ?? last.domain, last.threadId, accessOf(listed));
      return;
    }
    // A conversation nothing was sent in yet is not listed, and there is nothing in it to go back to but its agent.
    if (last) useWorkspace.getState().setDomain(last.domain);
    useChat.getState().startFresh();
  }, [sessions]);
  return { runOpen, resume };
}
