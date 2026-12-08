// The class name `session-item` and the ids `sessionList` and `newChat` are what the tests find things by.
import { useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";
import type { SessionSummary } from "@/shared/api";
import { button, cx, label, retryLine, skeleton } from "@/shared/lib/classes";
import { groupByAge } from "./group";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";

const item =
  "session-item block w-full cursor-pointer truncate rounded-lg px-2.5 py-1.5 text-left text-[0.82rem] text-ink-2 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default disabled:opacity-50 aria-[current=page]:bg-surface-hover aria-[current=page]:font-medium aria-[current=page]:text-ink aria-[current=page]:opacity-100";

function Rows({ sessions, domain }: { sessions: SessionSummary[]; domain: string }) {
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  return (
    <ul>
      {sessions.map((session) => {
        const current = session.thread_id === threadId;
        return (
          <li key={session.thread_id}>
            <button
              type="button"
              className={item}
              title={session.title}
              aria-current={current ? "page" : undefined}
              disabled={streaming}
              onClick={() => void openIn(domain, session.thread_id, accessOf(session))}
            >
              {session.title}
              {/* Another person's, open to this one by role: the tag says it is not theirs alone (specs/031). */}
              {session.shared && <span className="session-team ml-1.5 rounded-full border border-line px-1.5 text-[0.62rem] text-muted">Team</span>}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** `signedOut`: nothing is read, since it could only be refused, and the person is told what to do instead. */
export function SessionList({ ready, signedOut, names, className }: { ready: boolean; signedOut: boolean; names: Record<string, string>; className?: string }) {
  const domain = useWorkspace((state) => state.domain);
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const startFresh = useChat((state) => state.startFresh);
  const { data: everything = [], isPending, isError, refetch } = useSessions(ready && !signedOut);
  // A run a pipeline started is listed under "System runs" (SystemRuns.tsx), not among the person's conversations.
  const sessions = everything.filter((session) => !session.system_run);
  const none = sessions.length === 0;
  // A server that does not answer `?domain=*` sends only this domain's, without saying so.
  const mine = sessions.filter((session) => (session.domain ?? domain) === domain);
  const elsewhere = [...new Set(sessions.map((session) => session.domain).filter((other): other is string => Boolean(other) && other !== domain))];
  // A brand-new thread is not listed until its first turn is recorded.
  const listed = everything.some((session) => session.thread_id === threadId && (session.system_run || (session.domain ?? domain) === domain));

  return (
    <nav id="sessionList" aria-label="Conversations" className={cx("flex flex-col gap-2 px-2 pt-3", className)}>
      <div className="flex items-center justify-between gap-2 px-2">
        <h2 className={label}>Conversations</h2>
        <button type="button" id="newChat" className={cx(button, "text-xs")} title="Start a new conversation" disabled={streaming} onClick={startFresh}>
          Start new
        </button>
      </div>
      <div className="relative min-h-0 flex-1 overflow-y-auto pb-3">
        {!listed && (
          <div className="rounded-lg bg-surface-hover px-2.5 py-1.5 text-[0.82rem] font-medium" aria-current="page">
            New conversation
          </div>
        )}
        {signedOut && none && <p className="px-2.5 py-1.5 text-xs text-muted">Sign in to see your conversations.</p>}
        {!signedOut && isPending && (
          <output aria-label="Loading your conversations" className="sessions-skeleton flex flex-col gap-1.5 px-2.5 py-1.5">
            <div className={cx(skeleton, "h-5 w-4/5")} />
            <div className={cx(skeleton, "h-5 w-3/5")} />
            <div className={cx(skeleton, "h-5 w-2/3")} />
          </output>
        )}
        {!signedOut && isError && none && (
          <p className={retryLine}>
            Couldn't load your conversations ·{" "}
            <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
              Retry
            </button>
          </p>
        )}
        {!signedOut && !isPending && !isError && none && <p className="px-2.5 py-1.5 text-xs text-muted">Your first message starts one.</p>}
        {groupByAge(mine).map((group) => (
          <section key={group.label} aria-label={group.label}>
            <h3 className="px-2.5 pt-2.5 pb-1 text-[0.68rem] font-semibold text-muted">{group.label}</h3>
            <Rows sessions={group.sessions} domain={domain} />
          </section>
        ))}
        {/* The other domains, folded: this one is where the person is. */}
        {elsewhere.map((other) => {
          const rows = sessions.filter((session) => session.domain === other);
          return (
            <details key={other} className="other-domain pt-2.5">
              <summary className="cursor-pointer px-2.5 text-[0.68rem] font-semibold text-muted">
                {names[other] ?? other} ({rows.length})
              </summary>
              <Rows sessions={rows} domain={other} />
            </details>
          );
        })}
      </div>
    </nav>
  );
}
