import { useChat } from "@/features/chat";
import { iconButton } from "@/shared/lib/classes";
import { Icon } from "@/shared/ui/icons";
import { useSessions } from "./queries";

/** Which conversation this is, above its transcript: the list that says so may be put away, or in a phone's drawer. `onRuns`: back to the page a run was opened from. */
export function ConversationTitle({ enabled, onRuns }: { enabled: boolean; onRuns: () => void }) {
  const threadId = useChat((state) => state.threadId);
  const { data: sessions = [] } = useSessions(enabled);
  const session = sessions.find((candidate) => candidate.thread_id === threadId);
  const title = session?.mail_subject || session?.title || "New conversation";
  return (
    <h1 id="conversationTitle" className="flex min-w-0 flex-1 items-center gap-2 text-sm font-semibold">
      {/* A run is not in the conversation column, so what lists it is one click away from it. */}
      {session?.system_run && (
        <button type="button" id="backToRuns" className={iconButton} title="Back to System runs" aria-label="Back to System runs" onClick={onRuns}>
          <Icon name="back" label="" className="size-4" />
        </button>
      )}
      <span className="truncate" title={title}>
        {title}
      </span>
      {/* Every run is the team's: said of a person's conversation only. */}
      {session?.shared && !session.system_run && <span className="shrink-0 rounded-full border border-line px-1.5 text-xs font-medium text-muted">Team</span>}
    </h1>
  );
}
