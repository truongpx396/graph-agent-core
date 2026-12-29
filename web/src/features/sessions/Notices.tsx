// What the team channel told the tenant (specs/034, Parts 4 and 5): the mail watcher's alerts and digest, a run waiting, stopped or cancelled, an escalation.
// Critical first, as the server orders them; a page of its own in the navigation. The id `notices`, `noticesSeen` and the class names `notice-item` and `notice-new`
// are what the tests find it by; the count is the navigation's (`notices-count`).
import { useMemo } from "react";
import { useChat } from "@/features/chat";
import type { Notice } from "@/shared/api";
import { cx, pageTitle } from "@/shared/lib/classes";
import { useNow } from "@/shared/lib/useNow";
import { ago } from "./ago";
import type { Inbox } from "./inbox";
import { openLinked } from "./link";
import { keyed, type NoticePart, noticeView } from "./noticeText";
import { useSessions } from "./queries";
import { playbookWords, subjectsByReference } from "./runTitle";

const row = "notice-item block w-full rounded-xl border-l-2 px-3.5 py-2.5 text-left text-sm";

/** What the page picked out of a notice's text (`noticeView`): a lead, a ticket, a reference. The words are the notice's own. */
function Part({ part }: { part: NoticePart }) {
  if (part.kind === "strong") return <strong className="notice-strong font-semibold text-ink">{part.text}</strong>;
  if (part.kind === "code") return <code className="notice-ref rounded bg-surface-hover px-1 font-mono text-[0.78em] text-ink-2">{part.text}</code>;
  if (part.kind === "muted") return <span className="text-muted">{part.text}</span>;
  return <>{part.text}</>;
}

/** `onOpen`: a notice's conversation was chosen, so the chat is shown. */
export function Notices({ inbox, names, onOpen }: { inbox: Inbox; names: Record<string, string>; onOpen: () => void }) {
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  const { data: sessions = [] } = useSessions(true);
  const now = useNow(60_000);
  const { notices, seen, fresh } = inbox;
  // A notice names a run by its reference, which says nothing about the mail: the person's own list knows the subject, when they may read the team's mail.
  const subjects = useMemo(() => subjectsByReference(sessions), [sessions]);
  const where = (notice: Notice) => (notice.domain ? (names[notice.domain] ?? notice.domain) : "Team");
  return (
    <section id="notices" aria-label="Notices" className="relative flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="mb-3 flex shrink-0 items-center gap-2">
        <h2 className={pageTitle}>Notices</h2>
        {fresh > 0 && (
          <button type="button" id="noticesSeen" className="ml-auto cursor-pointer text-xs font-semibold text-accent" onClick={inbox.catchUp}>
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
          const view = noticeView(notice.text);
          const subject = view.reference ? subjects.get(view.reference) : undefined;
          const marks = (
            <>
              {notice.id > seen && <span className="notice-new mr-1 inline-block size-1.5 rounded-full bg-accent align-middle" aria-label="New" />}
              {critical && <span className="mr-1 font-semibold text-danger">Critical</span>}
            </>
          );
          const body = (
            <>
              {view.run ? (
                <span className="notice-run block">
                  <span className="block text-ink-2">
                    {marks}
                    <strong className="notice-strong font-semibold text-ink">{view.run.headline}</strong>
                  </span>
                  {subject && <span className="notice-subject mt-0.5 block break-words font-medium text-ink">{subject}</span>}
                  <span className="mt-0.5 block break-words text-xs text-muted">
                    <span className="notice-playbook font-medium text-ink-2" title={`${view.run.playbook} · ${view.run.reference}`}>
                      {playbookWords(view.run.playbook)}
                    </span>
                    {!subject && (
                      <>
                        {" · "}
                        <code className="notice-ref font-mono">{view.run.reference}</code>
                      </>
                    )}
                  </span>
                  {/* The standing invitation to open it repeats what clicking the notice does: kept, but out of the way. */}
                  <span className={cx("notice-detail mt-1 block text-xs", view.run.routine ? "text-muted" : "text-ink-2")}>{view.run.detail}</span>
                </span>
              ) : (
                <>
                  <span className="line-clamp-4 whitespace-pre-line break-words text-ink-2">
                    {marks}
                    {keyed(view.parts).map(({ key, part }) => (
                      <Part key={key} part={part} />
                    ))}
                  </span>
                  {subject && <span className="notice-subject mt-0.5 block break-words text-xs font-medium text-ink">About the mail: {subject}</span>}
                </>
              )}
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
