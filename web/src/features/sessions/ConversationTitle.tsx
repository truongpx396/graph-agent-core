import { useChat } from "@/features/chat";
import { useSessions } from "./queries";

/** Which conversation this is, above its transcript: the list that says so may be put away, or in a phone's drawer. */
export function ConversationTitle({ enabled }: { enabled: boolean }) {
  const threadId = useChat((state) => state.threadId);
  const { data: sessions = [] } = useSessions(enabled);
  const session = sessions.find((candidate) => candidate.thread_id === threadId);
  const title = session?.mail_subject || session?.title || "New conversation";
  return (
    <h1 id="conversationTitle" className="flex min-w-0 flex-1 items-center gap-2 text-sm font-semibold">
      <span className="truncate" title={title}>
        {title}
      </span>
      {session?.shared && <span className="shrink-0 rounded-full border border-line px-1.5 text-[0.62rem] font-medium text-muted">Team</span>}
    </h1>
  );
}
