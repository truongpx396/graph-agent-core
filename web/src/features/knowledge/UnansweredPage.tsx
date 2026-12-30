// What people asked and the documents did not answer, the most asked first (RETRIEVAL_AND_MODEL_PATTERNS.md 222): each line is a gap in the knowledge base. Only a knowledge
// editor has it. It never says who asked, nor in which conversation: the server does not send it. The id `unanswered` and the classes `unanswered-item`, `unanswered-times`
// and `unanswered-done` are what the tests find it by.
import { useState } from "react";
import type { UnansweredQuestion } from "@/shared/api";
import { button, cx, retryLine, skeleton } from "@/shared/lib/classes";
import { useSettle, useUnanswered } from "./queries";

const WHY: Record<UnansweredQuestion["reason"], { words: string; about: string }> = {
  nothing_found: { words: "No document found", about: "Nothing in the knowledge base matched" },
  incomplete: { words: "Document lacks this", about: "Documents on the subject exist, but not with this point in them" },
  not_helpful: { words: "Marked not helpful", about: "A person marked the answer down" },
};
const count = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short" });

function Item({ item, agent, busy, onDone }: { item: UnansweredQuestion; agent: string; busy: boolean; onDone: () => void }) {
  const why = WHY[item.reason];
  const others = item.also_asked ?? [];
  return (
    <li className="unanswered-item flex items-start gap-3 rounded-xl border border-line bg-surface p-3">
      <span className="unanswered-times mt-0.5 min-w-10 shrink-0 rounded-lg bg-accent-soft px-1.5 py-1 text-center text-sm font-semibold text-accent" aria-hidden="true">
        {item.times}×
      </span>
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <h2 className="text-sm font-medium break-words text-ink">{item.question}</h2>
        <p className="text-xs text-muted">
          Asked {count(item.times, "time", "times")} by {count(item.people, "person", "people")} · {agent} · last on {day(item.last_asked)}
        </p>
        <p className="text-xs text-ink-2" title={why.about}>
          {why.words}
          {item.searched_for && <span className="text-muted"> · searched for “{item.searched_for}”</span>}
        </p>
        {others.length > 0 && (
          <details className="text-xs text-ink-2">
            <summary className="cursor-pointer text-muted">Also asked as</summary>
            <ul className="mt-1 list-disc pl-5">
              {others.map((words) => (
                <li key={words} className="break-words">
                  {words}
                </li>
              ))}
            </ul>
          </details>
        )}
      </div>
      <button type="button" className={cx(button, "unanswered-done shrink-0")} title="Take it off the list. It comes back if someone asks again" aria-label={`Done: ${item.question}`} disabled={busy} onClick={onDone}>
        Done
      </button>
    </li>
  );
}

export function UnansweredPage({ enabled, names }: { enabled: boolean; names: Record<string, string> }) {
  const { data, isPending, isError, refetch } = useUnanswered(enabled);
  const settle = useSettle();
  /** The last question taken off, so a slip can be taken back. */
  const [last, setLast] = useState<UnansweredQuestion | null>(null);
  const change = (item: UnansweredQuestion, settled: boolean) =>
    settle.mutate({ domain: item.domain, keys: item.keys, until: item.last_asked, settled }, { onSuccess: () => setLast(settled ? item : null) });
  const questions = data?.questions ?? [];
  return (
    <section id="unanswered" aria-label="Unanswered questions" className="relative flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pb-6">
      {data?.can_read && (
        <p className="text-sm text-ink-2">
          What people asked and your documents did not answer, the most asked first. Upload a document that covers one, then mark it done. It comes back if someone asks again.
        </p>
      )}
      <output className="block text-xs empty:hidden">
        {settle.isError ? (
          <span className="text-danger">Couldn't change the list: {settle.error.message}</span>
        ) : (
          last && (
            <span className="flex items-center gap-2 text-ink-2">
              <span className="min-w-0 truncate">Done: {last.question}</span>
              <button type="button" className="shrink-0 cursor-pointer font-semibold text-accent" disabled={settle.isPending} onClick={() => change(last, false)}>
                Undo
              </button>
            </span>
          )
        )}
      </output>
      {enabled && isPending && <div className={cx(skeleton, "h-24")} aria-hidden />}
      {isError && !data && (
        <p className={retryLine}>
          Couldn't load the questions ·{" "}
          <button type="button" className="cursor-pointer font-semibold text-accent" onClick={() => void refetch()}>
            Retry
          </button>
        </p>
      )}
      {data && !data.can_read && <p className="mt-6 text-center text-sm text-muted">This list is for the people who maintain the documents. Your account isn't one of them, or it isn't turned on here.</p>}
      {data?.can_read && questions.length === 0 && <p className="mt-6 text-center text-sm text-muted">No open questions. A question shows here when an assistant can't answer it from your documents.</p>}
      <ul className="flex flex-col gap-2">
        {questions.map((item) => (
          <Item key={`${item.domain} ${item.keys[0]}`} item={item} agent={names[item.domain] ?? item.domain} busy={settle.isPending} onDone={() => change(item, true)} />
        ))}
      </ul>
    </section>
  );
}
