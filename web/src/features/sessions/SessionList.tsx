// The class name `session-item` and the id `sessionList` are what the tests find things by.
import { useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";
import type { SessionSummary } from "@/shared/api";
import { cx, retryLine, skeleton } from "@/shared/lib/classes";
import type { ListProps } from "./Conversations";
import { groupByAge } from "./group";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";
import { matches } from "./search";

const item =
  "session-item relative flex w-full cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-left text-sm text-ink-2 phone:min-h-11 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default disabled:opacity-50 aria-[current=page]:bg-surface-hover aria-[current=page]:font-medium aria-[current=page]:text-ink aria-[current=page]:opacity-100";

function Rows({ sessions, domain, onOpen }: { sessions: SessionSummary[]; domain: string; onOpen: () => void }) {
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
              onClick={() => {
                onOpen();
                void openIn(domain, session.thread_id, accessOf(session));
              }}
            >
              <span className="truncate">{session.title}</span>
              {/* Another person's, open to this one by role: the tag says it is not theirs alone (specs/031). */}
              {session.shared && <span className="session-team ml-auto shrink-0 rounded-full border border-line px-1.5 text-[0.62rem] text-muted">Team</span>}
            </button>
          </li>
        );
      })}
    </ul>
  );
}

/** `signedOut`: nothing is read, since it could only be refused, and the person is told what to do instead. */
export function SessionList({ ready, signedOut, names, query, onOpen }: ListProps) {
  const domain = useWorkspace((state) => state.domain);
  const threadId = useChat((state) => state.threadId);
  const { data: everything = [], isPending, isError, refetch } = useSessions(ready && !signedOut);
  // A run a pipeline started is listed under "System runs" (SystemRuns.tsx), not among the person's conversations.
  const own = everything.filter((session) => !session.system_run);
  const none = own.length === 0;
  const sessions = own.filter((session) => matches(session, query));
  // A server that does not answer `?domain=*` sends only this domain's, without saying so.
  const mine = sessions.filter((session) => (session.domain ?? domain) === domain);
  const elsewhere = [...new Set(sessions.map((session) => session.domain).filter((other): other is string => Boolean(other) && other !== domain))];
  // A brand-new thread is not listed until its first turn is recorded.
  const listed = everything.some((session) => session.thread_id === threadId && (session.system_run || (session.domain ?? domain) === domain));

  return (
    <nav id="sessionList" aria-label="Conversations" className="flex flex-col border-t border-line px-2 pt-2 desk:min-h-0 desk:flex-1">
      <div className="relative pb-3 desk:min-h-0 desk:flex-1 desk:overflow-y-auto">
        {!listed && query === "" && (
          <div className="rounded-lg bg-surface-hover px-2.5 py-1.5 text-sm font-medium" aria-current="page">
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
            <h3 className="px-2.5 pt-2.5 pb-1 text-xs font-semibold text-muted">{group.label}</h3>
            <Rows sessions={group.sessions} domain={domain} onOpen={onOpen} />
          </section>
        ))}
        {/* The other domains, folded: this one is where the person is. A search opens them, or what it found there would stay out of sight. */}
        {elsewhere.map((other) => {
          const rows = sessions.filter((session) => session.domain === other);
          return (
            <details key={other} className="other-domain pt-2.5" open={query !== "" || undefined}>
              <summary className="cursor-pointer px-2.5 text-xs font-semibold phone:py-2 text-muted">
                {names[other] ?? other} ({rows.length})
              </summary>
              <Rows sessions={rows} domain={other} onOpen={onOpen} />
            </details>
          );
        })}
      </div>
    </nav>
  );
}
