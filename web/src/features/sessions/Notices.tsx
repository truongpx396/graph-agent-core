// What the team channel told the tenant (specs/034, Parts 4 and 5): the mail watcher's alerts and digest, a run waiting, stopped or cancelled, an escalation.
// Critical first, as the server orders them; a page of its own in the header. The id `notices`, `noticesSeen` and the class names `notice-item` and `notice-new`
// are what the tests find it by; the count is the header's (`notices-count`).
import { useChat } from "@/features/chat";
import type { Notice } from "@/shared/api";
import { cx, label } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { ago } from "./ago";
import type { Inbox } from "./inbox";
import { openLinked } from "./link";
import { useSessions } from "./queries";

const row = "notice-item block w-full rounded-xl border-l-2 px-3.5 py-2.5 text-left text-sm";

/** `onOpen`: a notice's conversation was chosen, so the chat is shown. */
export function Notices({ inbox, names, onOpen }: { inbox: Inbox; names: Record<string, string>; onOpen: () => void }) {
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const { data: sessions = [] } = useSessions(true);
  const now = useNow(60_000);
  const { notices, seen, fresh } = inbox;
  const where = (notice: Notice) => (notice.domain ? (names[notice.domain] ?? notice.domain) : "Team");
  return (
    <section id="notices" aria-label="Notices" className="relative flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="mb-3 flex shrink-0 items-center gap-2">
        <h2 className={label}>Notices</h2>
        {fresh > 0 && (
          <button type="button" id="noticesSeen" className="ml-auto cursor-pointer text-[0.75rem] font-semibold text-accent" onClick={inbox.catchUp}>
            Mark all seen
          </button>
        )}
      </div>
      {/* For anyone the operator did not make the team this is the only state. A failed read says nothing either: the same events are in "Needs you" and the
          team's own channel. */}
      {notices.length === 0 && <p className="notices-empty mt-6 text-center text-sm text-muted">Nothing the team was told.</p>}
      <ul className="flex flex-col gap-2">
        {notices.map((notice) => {
          const critical = notice.severity === "critical";
          const body = (
            <>
              <span className="line-clamp-4 whitespace-pre-line break-words text-ink-2">
                {notice.id > seen && <span className="notice-new mr-1 inline-block size-1.5 rounded-full bg-accent align-middle" aria-label="New" />}
                {critical && <span className="mr-1 font-semibold text-danger">Critical</span>}
                {notice.text}
              </span>
              <span className="mt-0.5 block truncate text-xs text-muted">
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
                  onClick={() => {
                    onOpen();
                    void openLinked(domain, threadId, sessions);
                  }}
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
