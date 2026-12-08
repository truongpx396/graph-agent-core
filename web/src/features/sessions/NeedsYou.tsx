// What is waiting for the person, in any domain, one click from its card. The id `needsYou` is what the tests find it by.
import { useState } from "react";
import { useChat } from "@/features/chat";
import { label, retryLine } from "@/shared/lib/classes";
import { useNotifications } from "./notify";
import { accessOf, openIn } from "./openSession";
import { useApprovals, useSessions } from "./queries";
import { RunTags } from "./tags";

const item =
  "needs-you-item block w-full cursor-pointer rounded-lg px-2.5 py-1.5 text-left text-[0.82rem] text-ink-2 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default disabled:opacity-50 aria-[current=page]:bg-surface-hover aria-[current=page]:text-ink";

export function NeedsYou({ ready, signedOut, names }: { ready: boolean; signedOut: boolean; names: Record<string, string> }) {
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const [background, setBackground] = useState(false);
  const { data: waiting, isError, refetch } = useApprovals(ready && !signedOut, background);
  const { permission, ask } = useNotifications(signedOut ? undefined : waiting);
  // A system run's tags, from the conversation list: the pause says what is asked, the tags what the event was flagged with.
  const { data: sessions = [] } = useSessions(ready && !signedOut);
  const labelsOf = (thread: string) => sessions.find((session) => session.thread_id === thread)?.labels;
  if (background !== (permission === "granted")) setBackground(permission === "granted");
  const count = waiting?.length ?? 0;
  // Nothing waiting is the usual state, and says nothing.
  if (signedOut || (count === 0 && !isError)) return null;
  return (
    // The list scrolls, not the section: the heading and "Notify me" stay. Narrow, the sidebar has no height of its own, so a percentage limits nothing.
    <section id="needsYou" aria-label="Needs you" className="flex max-h-[40%] shrink-0 flex-col border-b border-line px-2 pt-3 pb-2 max-[700px]:max-h-[30vh]">
      <div className="flex shrink-0 items-center gap-2 px-2">
        <h2 className={label}>Needs you</h2>
        {count > 0 && <span className="needs-you-count rounded-full bg-accent px-1.5 text-[0.65rem] font-bold text-accent-contrast">{count}</span>}
        {permission === "default" && (
          <button type="button" className="ml-auto cursor-pointer text-[0.7rem] font-semibold text-accent" onClick={() => void ask()}>
            Notify me
          </button>
        )}
      </div>
      {isError && count === 0 && (
        <p className={retryLine}>
          Couldn't check what needs you ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
            Retry
          </button>
        </p>
      )}
      <ul className="relative min-h-0 overflow-y-auto">
        {waiting?.map(({ items = [], ...approval }) => (
          <li key={approval.thread_id}>
            <button
              type="button"
              className={item}
              aria-current={approval.thread_id === threadId ? "page" : undefined}
              disabled={streaming}
              onClick={() => void openIn(approval.domain, approval.thread_id, accessOf(approval.shared ? { shared: true, can_send: true, can_approve: true } : {}))}
            >
              <span className="block truncate font-medium">
                {items[0]?.title ?? "Run an action"}
                {items.length > 1 && ` and ${items.length - 1} more`}
              </span>
              <span className="block truncate text-xs text-muted">
                {names[approval.domain] ?? approval.domain} · {approval.session_title}
                {approval.shared && " · Team"}
              </span>
              <RunTags labels={labelsOf(approval.thread_id)} className="mt-1" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
