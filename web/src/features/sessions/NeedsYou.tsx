// What is waiting for the person, in any domain: a page of its own in the navigation (specs/034, Part 5), one click from each pause's card. The id `needsYou` and the
// class name `needs-you-item` are what the tests find it by; the count is the navigation's (`needs-you-count`).
import { RunTags, useChat } from "@/features/chat";
import { pageTitle, retryLine } from "@/shared/lib/classes";
import type { Inbox } from "./inbox";
import { accessOf, openIn } from "./openSession";
import { useSessions } from "./queries";
import { isSystemRun, playbookWords, titleParts } from "./runTitle";

const item =
  "needs-you-item block w-full cursor-pointer rounded-xl border border-line px-3.5 py-2.5 text-left text-sm text-ink-2 focus-visible:outline-2 focus-visible:outline-accent enabled:hover:bg-surface-hover disabled:cursor-default disabled:opacity-50 aria-[current=page]:bg-surface-hover aria-[current=page]:text-ink";

/** `onOpen`: a conversation was chosen, so the chat is shown. */
export function NeedsYou({ inbox, names, onOpen }: { inbox: Inbox; names: Record<string, string>; onOpen: () => void }) {
  const threadId = useChat((state) => state.threadId);
  const streaming = useChat((state) => state.turn?.phase === "streaming");
  // A system run's tags, from the conversation list: the pause says what is asked, the tags what the event was flagged with.
  const { data: sessions = [] } = useSessions(true);
  const labelsOf = (thread: string) => sessions.find((session) => session.thread_id === thread)?.labels;
  const { waiting, waitingFailed, permission } = inbox;
  return (
    <section id="needsYou" aria-label="Needs you" className="relative flex min-h-0 flex-1 flex-col overflow-y-auto">
      <div className="mb-3 flex shrink-0 items-center gap-2">
        <h2 className={pageTitle}>Needs you</h2>
        {permission === "default" && (
          <button type="button" className="ml-auto cursor-pointer text-xs font-semibold text-accent" onClick={() => void inbox.ask()}>
            Notify me
          </button>
        )}
      </div>
      {waitingFailed && waiting.length === 0 && (
        <p className={retryLine}>
          Couldn't check what needs you ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={inbox.retry}>
            Retry
          </button>
        </p>
      )}
      {!waitingFailed && waiting.length === 0 && <p className="needs-you-empty mt-6 text-center text-sm text-muted">Nothing is waiting for you.</p>}
      <ul className="flex flex-col gap-2">
        {waiting.map(({ items = [], ...approval }) => {
          const run = titleParts(approval.session_title);
          return (
          <li key={approval.thread_id}>
            <button
              type="button"
              className={item}
              aria-current={approval.thread_id === threadId ? "page" : undefined}
              disabled={streaming}
              onClick={() => {
                onOpen();
                void openIn(approval.domain, approval.thread_id, accessOf(approval.shared ? { shared: true, can_send: true, can_approve: true } : {}));
              }}
            >
              <span className="block truncate font-medium text-ink">
                {items[0]?.title ?? "Run an action"}
                {items.length > 1 && ` and ${items.length - 1} more`}
              </span>
              {/* A run is told by the mail it is about, then by its playbook and reference: an id alone does not say which message it is. */}
              {approval.mail_subject && <span className="needs-you-subject block truncate text-sm text-ink-2">{approval.mail_subject}</span>}
              <span className="block truncate text-xs text-muted">
                {names[approval.domain] ?? approval.domain} ·{" "}
                {isSystemRun(approval.thread_id) && run.reference ? (
                  <>
                    <span title={approval.session_title}>{playbookWords(run.name)}</span>
                    {!approval.mail_subject && (
                      <>
                        {" · "}
                        <code className="needs-you-ref font-mono">{run.reference}</code>
                      </>
                    )}
                  </>
                ) : (
                  approval.session_title
                )}
                {approval.shared && " · Team"}
              </span>
              <RunTags labels={labelsOf(approval.thread_id)} className="mt-1" />
            </button>
          </li>
          );
        })}
      </ul>
    </section>
  );
}
