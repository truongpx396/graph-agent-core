// What the team channel told the tenant, beside what needs the person (specs/034, Part 4): the mail watcher's alerts and digest, a run waiting or cancelled, an
// escalation. Critical first, as the server orders them. The id `notices` and the class names `notice-item` and `notices-count` are what the tests find it by.
import { useState } from "react";
import { useChat } from "@/features/chat";
import { useWorkspace } from "@/features/workspace";
import type { Notice } from "@/shared/api";
import { cx, label } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { ago } from "./ago";
import { openLinked } from "./link";
import { useNotices, useSessions } from "./queries";
import { lastSeen, markSeen } from "./seen";

const row = "notice-item block w-full rounded-lg border-l-2 px-2.5 py-1.5 text-left text-[0.8rem]";

export function Notices({ ready, signedOut, names }: { ready: boolean; signedOut: boolean; names: Record<string, string> }) {
  const tenant = useWorkspace((state) => state.tenant);
  const principal = useWorkspace((state) => state.principal);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const { data: notices = [] } = useNotices(ready && !signedOut);
  const { data: sessions = [] } = useSessions(ready && !signedOut);
  const now = useNow(60_000);
  const [seen, setSeen] = useState(() => lastSeen(tenant, principal));
  // Nothing to say is the usual state, and for anyone the operator did not make the team it is the only one: say nothing. A failed read says nothing either;
  // the same events are in "Needs you" and the team's own channel.
  if (signedOut || notices.length === 0) return null;
  const fresh = notices.filter((notice) => notice.id > seen);
  const freshCritical = fresh.some((notice) => notice.severity === "critical");
  const catchUp = () => {
    const newest = Math.max(...notices.map((notice) => notice.id));
    markSeen(tenant, principal, newest);
    setSeen(newest);
  };
  const where = (notice: Notice) => (notice.domain ? (names[notice.domain] ?? notice.domain) : "Team");
  return (
    <section id="notices" aria-label="Notices" className="flex max-h-[30%] shrink-0 flex-col border-b border-line px-2 pt-3 pb-2 max-[700px]:max-h-[25vh]">
      <div className="flex shrink-0 items-center gap-2 px-2">
        <h2 className={label}>Notices</h2>
        {fresh.length > 0 && (
          <span
            className={cx("notices-count rounded-full px-1.5 text-[0.65rem] font-bold", freshCritical ? "bg-danger text-accent-contrast" : "bg-surface-hover text-ink-2")}
            title={`${fresh.length} new since you last caught up`}
          >
            {fresh.length}
          </span>
        )}
        {fresh.length > 0 && (
          <button type="button" id="noticesSeen" className="ml-auto cursor-pointer text-[0.7rem] font-semibold text-accent" onClick={catchUp}>
            Mark all seen
          </button>
        )}
      </div>
      <ul className="relative mt-1 flex min-h-0 flex-col gap-1 overflow-y-auto">
        {notices.map((notice) => {
          const critical = notice.severity === "critical";
          const body = (
            <>
              <span className="line-clamp-3 whitespace-pre-line break-words text-ink-2">
                {notice.id > seen && <span className="notice-new mr-1 inline-block size-1.5 rounded-full bg-accent align-middle" aria-label="New" />}
                {critical && <span className="mr-1 font-semibold text-danger">Critical</span>}
                {notice.text}
              </span>
              <span className="mt-0.5 block truncate text-[0.7rem] text-muted">
                {where(notice)} · {notice.channel} · {ago(notice.created_at, now)}
              </span>
            </>
          );
          const tone = critical ? "border-danger bg-danger-soft" : "border-line";
          const threadId = notice.thread_id;
          const domain = notice.domain;
          return (
            <li key={notice.id} data-severity={notice.severity}>
              {threadId && domain ? (
                <button
                  type="button"
                  className={cx(row, tone, "cursor-pointer enabled:hover:bg-surface-hover disabled:cursor-default disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-accent")}
                  title="Open the conversation"
                  disabled={streaming}
                  onClick={() => void openLinked(domain, threadId, sessions)}
                >
                  {body}
                </button>
              ) : (
                <div className={cx(row, tone)}>{body}</div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
